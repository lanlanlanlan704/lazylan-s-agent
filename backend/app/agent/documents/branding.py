# 学校标识：校名、校徽图片、Word 扉页。
# 校徽图片可选，放在 documents/assets/school_logo.png；没有图片时自动退化为校名文字，不会报错。
# 校名走 APP_SCHOOL_NAME（见 agent/config.py），仓库里不内置任何具体学校的标识。

from pathlib import Path

from app.agent import config

ASSETS_DIR = Path(__file__).resolve().parent / "assets"
LOGO_PATH = ASSETS_DIR / "school_logo.png"


def brand_name() -> str:
    """当前部署的学校名称，来自 APP_SCHOOL_NAME。"""
    return config.school_name()


# 每条横线的宽度（全角字符数），四行保持一致
VALUE_WIDTH = 10


def cover_page(doc, profile: dict | None) -> None:
    """给 Word 加一页扉页：上方居中校徽，下方左对齐的四行「标签：值 + 下划线」。

    profile 为空时值留空，只保留下划线方便打印后手填。
    """
    import math

    from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
    from docx.shared import Cm, Pt

    # 上方留白，把内容压到页面中上部
    for _ in range(5):
        doc.add_paragraph()

    logo = doc.add_paragraph()
    logo.alignment = WD_ALIGN_PARAGRAPH.CENTER
    if LOGO_PATH.is_file():
        logo.add_run().add_picture(str(LOGO_PATH), width=Cm(5))
    else:
        run = logo.add_run(brand_name())
        run.bold = True
        run.font.size = Pt(26)

    for _ in range(3):
        doc.add_paragraph()

    fields = [
        ("姓　名", (profile or {}).get("name", "")),
        ("学　号", (profile or {}).get("student_id", "")),
        ("年　级", (profile or {}).get("grade", "")),
        ("学　院", (profile or {}).get("department", "")),
    ]

    for label, value in fields:
        paragraph = doc.add_paragraph()
        paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
        # 四行统一缩进，标签左边界对齐
        paragraph.paragraph_format.left_indent = Cm(4.5)
        paragraph.paragraph_format.space_after = Pt(20)

        label_run = paragraph.add_run(f"{label}：")
        label_run.font.size = Pt(16)

        # 值下方加下划线：值 + 补足宽度的全角空格，保证四行横线一样长
        text = value or ""
        used = sum(2 if ord(ch) > 127 else 1 for ch in text)
        pad = max(0, VALUE_WIDTH - math.ceil(used / 2))
        value_run = paragraph.add_run(text + "　" * pad)
        value_run.font.size = Pt(16)
        value_run.underline = True

    # 扉页结束，另起一页写正文
    doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)


def _transparent_logo():
    """把校徽的白色背景去掉，返回临时 PNG 路径；失败时返回原图。"""
    from PIL import Image

    target = ASSETS_DIR / "school_logo_alpha.png"
    try:
        image = Image.open(LOGO_PATH).convert("RGBA")
        pixels = [
            (255, 255, 255, 0) if (r > 235 and g > 235 and b > 235) else (r, g, b, a)
            for r, g, b, a in image.getdata()
        ]
        image.putdata(pixels)
        image.save(target)
        return target
    except Exception:
        return LOGO_PATH


def stamp_logo_on_pptx(path, width_inches: float = 0.9) -> bool:
    """给一份 pptx 的每一页左上角贴上校徽，返回是否贴了。

    不依赖模型配合：导出后由后端直接加图片，保证每页都有、位置一致。
    贴之前把白底去掉，避免在深色页面上盖出白块。
    """
    if not LOGO_PATH.is_file():
        return False

    from pptx import Presentation
    from pptx.util import Inches

    logo = _transparent_logo()
    prs = Presentation(str(path))
    for slide in prs.slides:
        slide.shapes.add_picture(
            str(logo), Inches(0.3), Inches(0.22), width=Inches(width_inches)
        )
    prs.save(str(path))
    return True
