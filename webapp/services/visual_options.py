"""Whole-film choices shared by writing, preparation and rendering."""

LOOKS = {
    "可爱 3D 卡通": "Cute stylized 3D cartoon animation with rounded shapes, soft materials and playful colors.",
    "日系动漫": "Japanese 2D anime with clean ink outlines, expressive faces and cel shading.",
    "二维卡通": "Hand-drawn 2D cartoon animation with bold shapes, flat colors and expressive motion.",
    "写实电影": "Photorealistic cinematic imagery with natural textures and lifelike motion.",
    "黏土动画": "Stop-motion clay animation with handcrafted models and softly textured clay surfaces.",
    "水彩绘本": "Animated watercolor storybook illustrations with translucent washes and soft ink outlines.",
}

# First pass uses multiples of 32. Refinement doubles both axes.
SIZES = {
    "960x544": "横屏 · 默认",
    "544x960": "竖屏",
    "1024x576": "横屏 · 16∶9",
    "576x1024": "竖屏 · 9∶16",
    "768x768": "方形 · 1∶1",
    "768x576": "横屏 · 4∶3",
    "576x768": "竖屏 · 3∶4",
}
DEFAULT_SIZE = "960x544"


def dimensions(size, standard=False):
    if not isinstance(size, str) or size not in SIZES:
        raise ValueError("请选择支持的视频尺寸。")
    width, height = map(int, size.split("x"))
    return (2*width, 2*height) if standard else (width, height)


def image_dimensions(size=DEFAULT_SIZE):
    """Keep Tela H3 Image over its 4 MP floor, independent of video passes."""
    return image_area(*dimensions(size))


def image_area(w, h):
    from math import ceil, sqrt
    if min(w,h)<=0:
        raise ValueError("请检查 H3 图片工作流的宽高。")
    scale = max(1, 2048 / sqrt(w*h))
    return ceil(w*scale/32)*32, ceil(h*scale/32)*32


def configure(draft, look, size):
    dimensions(size)
    if not isinstance(look, str) or (look and look not in LOOKS):
        raise ValueError("请选择支持的全片画风。")
    board = draft["script"]
    draft.update(visual_style=look, video_size=size, original_look=board.get("look", ""))
    if look:
        board["look"] = look
        board["execution"]["look"] = LOOKS[look]
        for scene in draft["scenes"]:
            scene.pop("style_en", None)
