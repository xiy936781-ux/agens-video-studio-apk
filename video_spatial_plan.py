"""Offline validation and prompt construction for spatially continuous video plans."""
import hashlib
import ipaddress
import re
from urllib.parse import urlparse

MAX_TEXT = 6000
MAX_ITEM = 800
MAX_SEED = 2**31 - 1


def _text(value, field, limit=MAX_ITEM):
    if not isinstance(value, str):
        raise ValueError(field + " 必须是字符串")
    value = " ".join(value.split())
    if not value or len(value) > limit:
        raise ValueError(field + " 不能为空或超长")
    return value


def validate_public_image_url(value, field):
    if not isinstance(value, str) or len(value) > 4096:
        raise ValueError(field + " 必须是有效 HTTPS 图片 URL")
    parsed = urlparse(value)
    host = (parsed.hostname or "").lower().rstrip(".")
    try:
        address = ipaddress.ip_address(host)
        non_public_ip = not address.is_global
    except ValueError:
        non_public_ip = False
    if (parsed.scheme != "https" or not host or parsed.username or parsed.password
            or host in {"localhost", "localhost.localdomain"}
            or host.endswith(".local") or non_public_ip
            or not re.fullmatch(r"[a-z0-9.-]+", host)
            or any(not part or len(part) > 63 for part in host.split("."))):
        raise ValueError(field + " 必须是可公开访问的 HTTPS 图片 URL")
    return value


def validate_spatial_plan(raw, num_segments):
    """Validate a fixed place bible, seven anchor descriptions and connected camera path."""
    if not isinstance(raw, dict) or raw.get("version", 1) != 1:
        raise ValueError("spatial_plan 必须是 version=1 的对象")
    space_bible = _text(raw.get("space_bible"), "space_bible", MAX_TEXT)
    rules = raw.get("camera_rules", [])
    if not isinstance(rules, list) or len(rules) > 16:
        raise ValueError("camera_rules 必须是最多 16 条的数组")
    rules = [_text(x, "camera_rules 项", 400) for x in rules]
    anchors = raw.get("anchors")
    if not isinstance(anchors, list) or len(anchors) != num_segments + 1:
        raise ValueError("anchors 数量必须等于分段数加一")
    clean_anchors = []
    seen_ids = set()
    urls = []
    have_url = False
    missing_url = False
    for i, item in enumerate(anchors):
        if not isinstance(item, dict):
            raise ValueError("anchors[%d] 格式无效" % i)
        anchor_id = str(item.get("id") or ("K%d" % i))
        if not re.fullmatch(r"K[0-9]{1,2}", anchor_id) or anchor_id in seen_ids:
            raise ValueError("关键帧 ID 必须唯一且采用 K0、K1 格式")
        seen_ids.add(anchor_id)
        description = _text(item.get("description"), "anchors[%d].description" % i, 500)
        url = item.get("image_url")
        if url:
            url = validate_public_image_url(url, "anchors[%d].image_url" % i)
            have_url = True
        else:
            missing_url = True
        urls.append(url or None)
        clean_anchors.append({"id": anchor_id, "description": description,
                              **({"image_url": url} if url else {})})
    if have_url and missing_url:
        raise ValueError("关键帧图片必须全部提供或全部不提供，不能混用")

    shots = raw.get("shots")
    if not isinstance(shots, list) or len(shots) != num_segments:
        raise ValueError("shots 数量必须与视频分段数一致")
    clean_shots = []
    for i, item in enumerate(shots):
        if not isinstance(item, dict) or int(item.get("index", -1)) != i:
            raise ValueError("shots[%d] 编号或结构无效" % i)
        start_pose = _text(item.get("start_pose"), "shots[%d].start_pose" % i)
        end_pose = _text(item.get("end_pose"), "shots[%d].end_pose" % i)
        movement = _text(item.get("movement"), "shots[%d].movement" % i)
        beat = _text(item.get("beat"), "shots[%d].beat" % i)
        if i and start_pose != clean_shots[-1]["end_pose"]:
            raise ValueError("空间路径断开：第 %d 段起点必须与上一段终点完全一致" % (i + 1))
        if item.get("start_anchor", clean_anchors[i]["id"]) != clean_anchors[i]["id"]:
            raise ValueError("shots[%d] 起始关键帧编号与 anchors 不一致" % i)
        if item.get("end_anchor", clean_anchors[i + 1]["id"]) != clean_anchors[i + 1]["id"]:
            raise ValueError("shots[%d] 结束关键帧编号与 anchors 不一致" % i)
        clean_shots.append({"index": i, "start_pose": start_pose, "end_pose": end_pose,
                            "movement": movement, "beat": beat,
                            "start_anchor": clean_anchors[i]["id"],
                            "end_anchor": clean_anchors[i + 1]["id"]})
    return {"version": 1, "space_bible": space_bible, "camera_rules": rules,
            "anchors": clean_anchors, "shots": clean_shots,
            "keyframe_urls": urls if have_url else []}


def append_segment_prompt(prompt, plan, index):
    """Append immutable spatial invariants and the corresponding continuous camera move."""
    if not plan:
        return prompt
    shot = plan["shots"][index]
    lines = ["【全片固定空间圣经】" + plan["space_bible"]]
    lines.extend("【全片摄影机硬约束】" + rule for rule in plan["camera_rules"])
    lines.append("【本段连续摄影机路径】从“%s”到“%s”；运动方式：%s；本段画面事件：%s。" %
                 (shot["start_pose"], shot["end_pose"], shot["movement"], shot["beat"]))
    lines.append("本段必须以 %s 对应的构图开始，以 %s 对应的构图结束；不得切镜、瞬移、穿墙、改变建筑平面或改变物体固定位置。" %
                 (shot["start_anchor"], shot["end_anchor"]))
    lines.append("起止锚点描述：%s；%s。" %
                 (plan["anchors"][index]["description"], plan["anchors"][index + 1]["description"]))
    return prompt.rstrip() + "\n\n" + "\n".join(lines)


def stable_seed(prompt, task_id, supplied=None):
    if supplied is not None:
        if isinstance(supplied, bool) or not isinstance(supplied, int) or not 0 <= supplied <= MAX_SEED:
            raise ValueError("seed 必须是 0 到 2147483647 之间的整数")
        return supplied
    digest = hashlib.sha256((str(task_id) + "\0" + str(prompt)).encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big") % (MAX_SEED + 1)


def segment_seed(base_seed, index):
    return (int(base_seed) + int(index) * 7919) % (MAX_SEED + 1)
