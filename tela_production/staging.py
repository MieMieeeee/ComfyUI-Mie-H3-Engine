"""Resolve human-readable positions without passing untranslated prose to H3."""
import re

HAN = re.compile(r"[\u3400-\u9fff]")
MEAL = re.compile(r"吃菜|喝酒|进食|咀嚼|喝水|喝茶|喝汤|用餐|\b(?:eat|drink|chew|sip)(?:s|ing|ping)?\b", re.I)
# Common positions in legacy boards. Unknown prose requires a reviewed translation.
POSITIONS = {
    "画面左侧":"on the left of the frame", "画面右侧":"on the right of the frame",
    "画面中央":"at the center of the frame", "左":"on the left", "右":"on the right",
    "中":"at center", "居中":"centered", "正面居中":"centered facing the camera",
    "门口":"at the doorway", "面向手机":"facing the phone", "点单口":"at the ordering counter",
    "柜台前":"in front of the counter", "柜台后":"behind the counter", "柜台内":"behind the counter",
    "柜台外":"on the customer side of the counter", "面向柜台":"facing the counter",
    "画面右侧柜台内":"behind the counter on the right", "面向两位顾客":"facing both customers",
    "顾客左后方一位":"one place behind the customer on the left",
    "单人正面居中":"alone at center facing the camera", "独自正面居中":"alone at center facing the camera",
    "面前有一盘红豆派":"with a plate of red bean pastries in front",
    "屋内":"indoors", "灶台前":"at the stove", "面向顾客操作":"working facing the customers",
    "摊台前":"at the serving counter", "面向街道接待顾客":"serving towards the street",
    "办公桌后的转椅上":"seated in a swivel chair behind the desk",
    "面向画外用户":"facing the unseen user", "草地中央":"in the middle of the meadow",
    "林间小路上":"on the woodland path", "山坡上":"on the hillside", "家中":"at home",
}


def translate(position, names, label):
    if not HAN.search(position):
        return position
    words = []
    for part in re.split(r"[，,。；;]", position):
        part = part.strip()
        if not part:
            continue
        if part in POSITIONS:
            words.append(POSITIONS[part])
            continue
        facing = part.removeprefix("面向").split("和")
        if part.startswith("面向") and all(n in names for n in facing):
            words.append("facing " + " and ".join(names[n] for n in facing))
            continue
        for suffix, pattern in [("前方", "in front of "), ("旁", "beside "), ("对面", "opposite ")]:
            if part.endswith(suffix) and part[:-len(suffix)] in names:
                words.append(pattern + names[part[:-len(suffix)]])
                break
        else:
            raise ValueError(f"{label} 站位“{position}”缺少英文执行描述，请补充 blocking_en。")
    return ", ".join(words)


def opening(camera, scene):
    # The location is also needed when a composition reference is selected.
    desc = scene.get("description", "")
    framing = camera["framing"]
    movement, view = camera["movement"], camera["perspective"]
    if re.search(r"\bwide[ -](?:angle|shot|view)|\bfull (?:scene|view)|\bentire (?:\w+ ){0,3}(?:scene|stall|cart)", desc, re.I):
        framing = "wide_shot"
    if re.search(r"\b(?:cctv|surveillance)\b", desc, re.I):
        movement, view = "locked", "surveillance"
    if re.search(r"\b(?:high[ -](?:angle|fixed|mounted|cctv)|overhead|bird.s.eye|elevated)\b", desc, re.I):
        view = "high angle " + view
    return framing, movement, view


def verify_language(prompt, label):
    for line in prompt:
        if HAN.search(re.sub(r"<d>[^<>]*</d>", "", line)):
            raise ValueError(f"{label} 非对白区域含中文，请检查站位、人物或动作的英文描述。")
