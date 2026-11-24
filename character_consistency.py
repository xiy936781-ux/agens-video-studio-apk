"""Persistent character reference profiles for Agnes Video 2.5 long jobs."""
import base64
import os
import re
import shutil
from pathlib import Path
from urllib.parse import urlparse

MAX_PROFILES = 8
MAX_IMAGE_BYTES = 2 * 1024 * 1024
MAX_TOTAL_IMAGE_BYTES = 4 * 1024 * 1024
IMAGE_TYPES = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}


def image_limit(model):
    if model == "agnes-video-2.5-flash":
        return 5
    if model == "agnes-video-2.5":
        return 8
    raise ValueError("人物参考图仅支持 Agnes Video 2.5 / 2.5 Flash")


def validate(profiles, model):
    if profiles in (None, ""):
        return [], []
    if not isinstance(profiles, list) or len(profiles) > MAX_PROFILES:
        raise ValueError("角色档案必须是数组，且最多 8 个角色")
    limit = image_limit(model)
    chars, refs, total = [], [], 0
    for idx, item in enumerate(profiles, 1):
        if not isinstance(item, dict):
            raise ValueError("角色档案格式无效")
        name = str(item.get("name") or "").strip()
        appearance = str(item.get("appearance") or "").strip()
        wardrobe = str(item.get("wardrobe") or "").strip()
        images = item.get("images") or []
        if not name or len(name) > 48:
            raise ValueError("每个角色必须有名称（最多 48 字）")
        if not appearance or len(appearance) > 600:
            raise ValueError("角色“%s”必须填写固定外观描述（最多 600 字）" % name)
        if len(wardrobe) > 300:
            raise ValueError("角色“%s”的服装描述不能超过 300 字" % name)
        if not isinstance(images, list):
            raise ValueError("角色“%s”的参考图列表格式无效" % name)
        char = {"id": "CHAR_%03d" % idx, "name": name, "appearance": appearance,
                "wardrobe": wardrobe, "reference_numbers": []}
        for image in images:
            if not isinstance(image, str) or len(image) > 3_000_000:
                raise ValueError("角色参考图格式无效或过大")
            if image.startswith("https://"):
                parsed = urlparse(image)
                if len(image) > 2048 or not parsed.netloc or not parsed.hostname or parsed.username or parsed.password:
                    raise ValueError("HTTPS 角色参考图 URL 无效")
                ref = {"url": image}
            else:
                m = re.fullmatch(r"data:(image/(?:jpeg|png|webp));base64,([A-Za-z0-9+/=]+)", image)
                if not m:
                    raise ValueError("角色参考图仅支持 JPEG/PNG/WebP Data URI 或 HTTPS 地址")
                mime, encoded = m.groups()
                try:
                    data = base64.b64decode(encoded, validate=True)
                except Exception:
                    raise ValueError("角色参考图 Base64 无效") from None
                if not data or len(data) > MAX_IMAGE_BYTES:
                    raise ValueError("单张角色参考图必须小于等于 2MB")
                if mime == "image/png" and not data.startswith(b"\x89PNG\r\n\x1a\n"):
                    raise ValueError("PNG 参考图内容签名无效")
                if mime == "image/jpeg" and not data.startswith(b"\xff\xd8\xff"):
                    raise ValueError("JPEG 参考图内容签名无效")
                if mime == "image/webp" and not (data.startswith(b"RIFF") and data[8:12] == b"WEBP"):
                    raise ValueError("WebP 参考图内容签名无效")
                total += len(data)
                if total > MAX_TOTAL_IMAGE_BYTES:
                    raise ValueError("全部角色参考图合计不能超过 4MB")
                ref = {"mime": mime, "data": data}
            number = len(refs) + 1
            if number > limit:
                raise ValueError("当前模型最多接受 %d 张角色参考图" % limit)
            ref.update({"index": number, "character_id": char["id"]})
            refs.append(ref)
            char["reference_numbers"].append(number)
        chars.append(char)
    return chars, refs


def persist(data_dir, parent_id, profiles, model):
    """Write raw reference images with private permissions; jobs.json stores only metadata."""
    chars, refs = validate(profiles, model)
    if not refs:
        return chars, []
    if not re.fullmatch(r"lv_[0-9]{10,20}", str(parent_id)):
        raise ValueError("长视频任务 ID 无效")
    data_dir = Path(data_dir)
    base = data_dir / "character_refs"
    root = base / parent_id
    base.mkdir(parents=True, exist_ok=True)
    os.chmod(base, 0o700)
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    assets = []
    try:
        for ref in refs:
            if "url" in ref:
                assets.append({"index": ref["index"], "character_id": ref["character_id"], "url": ref["url"]})
                continue
            ext = IMAGE_TYPES[ref["mime"]]
            name = "ref_%02d%s" % (ref["index"], ext)
            path = root / name
            with path.open("xb") as f:
                f.write(ref["data"])
            os.chmod(path, 0o600)
            assets.append({"index": ref["index"], "character_id": ref["character_id"],
                           "relative_path": str(path.relative_to(data_dir)), "mime": ref["mime"]})
        return chars, assets
    except Exception:
        shutil.rmtree(root, ignore_errors=True)
        raise


def prompt_block(characters, include_picture_tags=True):
    if not characters:
        return ""
    lines = ["全片角色身份锁定（所有分段必须遵守，不得重新设计角色）："]
    for char in characters:
        tags = ", ".join("<Picture %d>" % int(n) for n in char.get("reference_numbers", [])) if include_picture_tags else ""
        lines.append("角色 %s：固定外观：%s。" % (char["name"], char["appearance"]))
        if char.get("wardrobe"):
            lines.append("角色 %s 的常规服装基准：%s；仅在剧情明确要求时换装。" %
                         (char["name"], char["wardrobe"]))
        if tags:
            lines.append("角色 %s 必须匹配 %s；保持同一张脸、五官比例、发型、肤色和体型，不得变成另一张脸。" %
                         (char["name"], tags))
        else:
            basis = ("当前首帧承接上一镜头末帧；" if not include_picture_tags
                     else "没有人物图片参考；")
            lines.append("角色 %s：%s严格以固定外观描述为基准，保持同一张脸、五官比例、发型、肤色和体型。" %
                         (char["name"], basis))
    lines.append("不同角色不得混淆；动作和表情可变，但身份特征不能改变。")
    return "\n".join(lines)


def _validate_frame_url(value, label):
    if not isinstance(value, str) or len(value) > 4096:
        raise ValueError(label + " URL 格式无效")
    parsed = urlparse(value)
    host = (parsed.hostname or "").lower()
    if (parsed.scheme != "https" or not host or parsed.username or parsed.password
            or host in ("localhost", "127.0.0.1", "::1") or host.endswith(".local")
            or not re.fullmatch(r"[a-z0-9.-]+", host)):
        raise ValueError(label + " 必须是可公开访问的 HTTPS 图片 URL")
    return value


def build_body(data_dir, parent, segment_prompt, first_frame=None, last_frame=None):
    model = parent.get("model") or "agnes-video-2.5-flash"
    has_keyframe = bool(first_frame or last_frame)
    block = prompt_block(parent.get("characters") or [], include_picture_tags=not has_keyframe)
    body = {"model": model, "prompt": ((block + "\n" + segment_prompt).strip() if block else segment_prompt),
            "seconds": str(parent.get("segment_seconds") or 10),
            "size": "720P" if model == "agnes-video-2.5-flash" else "1080P",
            "aspect_ratio": str(parent.get("aspect_ratio") or "16:9"), "mode": "text"}
    if parent.get("seed") is not None:
        seed = parent.get("seed")
        if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed <= 2147483647:
            raise ValueError("seed 必须是 0 到 2147483647 之间的整数")
        body["seed"] = seed
    if has_keyframe:
        if model not in ("agnes-video-2.5", "agnes-video-2.5-flash"):
            raise ValueError("首尾帧控制仅支持 Agnes Video 2.5 系列")
        if first_frame:
            body["first_frame"] = _validate_frame_url(first_frame, "首帧")
        if last_frame:
            body["last_frame"] = _validate_frame_url(last_frame, "尾帧")
        body["mode"] = "keyframe"
        return body
    assets = sorted(parent.get("character_reference_assets") or [], key=lambda x: int(x.get("index", 0)))
    if assets:
        if len(assets) > image_limit(model):
            raise ValueError("角色参考图超过模型限制")
        images, root = [], Path(data_dir).resolve()
        for asset in assets:
            if asset.get("url"):
                url = str(asset["url"])
                if not url.startswith("https://"):
                    raise ValueError("角色参考图 URL 必须使用 HTTPS")
                images.append(url)
                continue
            path = (Path(data_dir) / str(asset.get("relative_path") or "")).resolve()
            if not path.is_relative_to(root) or not path.is_file():
                raise ValueError("角色参考图文件不存在或路径无效")
            raw = path.read_bytes()
            if len(raw) > MAX_IMAGE_BYTES or asset.get("mime") not in IMAGE_TYPES:
                raise ValueError("角色参考图文件无效")
            images.append("data:%s;base64,%s" % (asset["mime"], base64.b64encode(raw).decode("ascii")))
        body["mode"] = "reference"
        body["images"] = images
    return body
