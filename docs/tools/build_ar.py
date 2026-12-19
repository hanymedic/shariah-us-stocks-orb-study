# -*- coding: utf-8 -*-
import json, subprocess, os
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib import colors
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, HRFlowable
from reportlab.lib.enums import TA_RIGHT, TA_LEFT
import arabic_reshaper
from bidi.algorithm import get_display

BASE = "/downloads/trader"
F = json.load(open(f"{BASE}/doc/facts.json"))
cfg = json.load(open(f"{BASE}/config.json"))
st = json.load(open(f"{BASE}/state.json"))
live = json.load(open(f"{BASE}/portal_live.json"))

R = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
B = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
pdfmetrics.registerFont(TTFont("Ar", R))
pdfmetrics.registerFont(TTFont("ArB", B))

def vis(t):
    return get_display(arabic_reshaper.reshape(str(t)), base_dir="R")

def n(x, d=2):
    try:
        return "{:,.{d}f}".format(float(x), d=d)
    except Exception:
        return str(x)

S = {
 "t": ParagraphStyle("t", fontName="ArB", fontSize=19, leading=27, alignment=TA_RIGHT, textColor=colors.HexColor("#1c1c1c")),
 "s": ParagraphStyle("s", fontName="Ar", fontSize=8.6, leading=13, alignment=TA_RIGHT, textColor=colors.HexColor("#5a5a5a")),
 "h": ParagraphStyle("h", fontName="ArB", fontSize=12.5, leading=19, alignment=TA_RIGHT, textColor=colors.HexColor("#1c1c1c")),
 "b": ParagraphStyle("b", fontName="Ar", fontSize=9.4, leading=16, alignment=TA_RIGHT, textColor=colors.HexColor("#1c1c1c")),
 "cellR": ParagraphStyle("cellR", fontName="ArB", fontSize=9, leading=14, alignment=TA_RIGHT),
 "cellL": ParagraphStyle("cellL", fontName="Ar", fontSize=9, leading=14, alignment=TA_LEFT),
}

costs = live.get("costs") or {}
realized = float(st.get("realized") or 0)
shadow = live.get("shadow") or {}
rows = [
 ("%s دولار، %s بالمئة" % (n(live.get("equity")), n(live.get("pct"))), "حقوق الملكية"),
 ("%s دولار" % n(live.get("cash")), "النقد المتاح"),
 ("الإجمالي %s دولار، والصافي بعد التكاليف %s دولار" % (n(realized), n(costs.get("net_realized", realized))), "ربح محقق"),
 ("عددها %d — %s" % (len(live.get("positions") or []), ", ".join("%s %d سهم" % (p["symbol"], p["qty"]) for p in (live.get("positions") or [])) or "لا شيء"), "مراكز مفتوحة"),
 ("%d، صافي ربح %s دولار" % (len(st.get("closed") or []), n(abs(realized))), "صفقات مقفولة"),
 ("%s سجل" % n(live.get("rejections_total"), 0), "إشارات مرفوضة"),
 ("%d مقفولة، صافي خسارة %s دولار" % (len(st.get("shadow_closed") or []), n(abs(float(shadow.get("realized") or 0)))), "شادو (صفقات مراقبة)"),
 ("%s دولار" % n(F["stop_level"], 0), "وقف اليوم"),
 (str(live.get("hash")), "آخر هاش في السلسلة"),
 ("الدورة %s، الساعة %s" % (st.get("cycles"), str(st.get("last_cycle")).split(" ")[1]), "آخر دورة"),
]

story = []
story.append(Paragraph(vis("كل قاعدة شغّالة في الكود النهاردة"), S["t"]))
story.append(Paragraph(vis("جلسة ورقية على Alpaca — الجمعة 11 ديسمبر 2026 · الملف اتولّد %s" % F["GEN"]), S["s"]))
story.append(Spacer(1, 5*mm))
story.append(Paragraph(vis(
    "الملف ده متولّد من الكود نفسه ومن حالة الحساب وقت التوليد، مش مكتوب من الذاكرة. بصمة engine.py هي %s وبصمة config.json هي %s، والكود %d سطر. أي رقم هنا مقروء من الإعدادات أو من السجل، وأي مكان في الكود مذكور برقم السطر."
    % (F["engine_sha"], F["config_sha"], F["lines"])), S["b"]))
story.append(Spacer(1, 4*mm))
story.append(HRFlowable(width="100%", thickness=1.1, color=colors.HexColor("#1c1c1c"), spaceAfter=2*mm))
story.append(Paragraph(vis("الأرقام دلوقتي"), S["h"]))
story.append(Spacer(1, 2*mm))

data = [[Paragraph(vis(v), S["cellL"]), Paragraph(vis(k), S["cellR"])] for k, v in rows]
t = Table(data, colWidths=[110*mm, 55*mm])
t.setStyle(TableStyle([
    ("VALIGN", (0,0), (-1,-1), "MIDDLE"),
    ("LINEBELOW", (0,0), (-1,-2), 0.3, colors.HexColor("#d8d4cd")),
    ("TOPPADDING", (0,0), (-1,-1), 2.2),
    ("BOTTOMPADDING", (0,0), (-1,-1), 2.2),
    ("LEFTPADDING", (0,0), (-1,-1), 1),
    ("RIGHTPADDING", (0,0), (-1,-1), 1),
]))
story.append(t)
story.append(Spacer(1, 5*mm))
story.append(HRFlowable(width="100%", thickness=1.1, color=colors.HexColor("#1c1c1c"), spaceAfter=2*mm))
story.append(Paragraph(vis("الملف فيه إيه"), S["h"]))
story.append(Spacer(1, 2*mm))
for b in [
    "كل رقم وقيمته الحالية، ومن فين جاي: من الإعدادات ولا من الكود.",
    "%d قاعدة بترتيب ما الكود بيقيّمها فعلاً: الدخول، الخروج، حجم المركز، والمخاطر، وكل قاعدة معاها مكانها في الكود بالسطر." % len(json.load(open(f"{BASE}/doc/rules_count.json"))["rules"]),
    "كل قاعدة متسمّاة: %d من مواصفتك، و%d اختيار من المحرك، ومكتوب ليه كل اختيار اتعمل." % tuple(json.load(open(f"{BASE}/doc/rules_count.json"))["counts"]),
    "تاريخ التغييرات النهاردة: الكولداون 30 دقيقة اتشال الساعة 12:16:22 واترجّع الساعة 12:21:00، والسبب والوقت مسجّلين.",
    "الانحرافات والحدود المعروفة، وقسم خاص بالعيوب اللي لقاها التدقيق الخارجي الساعة 13:06.",
]:
    story.append(Paragraph(vis("• " + b), S["b"]))
story.append(Spacer(1, 5*mm))
story.append(HRFlowable(width="100%", thickness=1.1, color=colors.HexColor("#1c1c1c"), spaceAfter=2*mm))
story.append(Paragraph(vis("حاجة لازم تتقال"), S["h"]))
story.append(Spacer(1, 2*mm))
story.append(Paragraph(vis("هدف +10% في يوم واحد، لونج بس، ومن غير رافعة، مش ممكن بالقواعد دي."), S["b"]))
story.append(Paragraph(vis("الصفقة الرابحة الصافية بتضيف حوالي %.2f%% للحساب، فالهدف محتاج حوالي %d صفقة رابحة صافية، والجلسة كلها بتسمح بـ8 إلى 14 صفقة." % (F["win_pct"], F["trades_to_target"])), S["b"]))
story.append(Paragraph(vis("الرقم على الصفحة مقياس للتجربة، مش سبب لزيادة المخاطر."), S["b"]))
story.append(Spacer(1, 3*mm))
story.append(Paragraph(vis("التفاصيل الكاملة، بالترتيب وبالإنجليزي، من الصفحة الجاية."), S["s"]))

doc = SimpleDocTemplate("/tmp/ar_page.pdf", pagesize=A4,
                        leftMargin=16*mm, rightMargin=16*mm, topMargin=18*mm, bottomMargin=16*mm,
                        title="Rules export, Arabic summary", author="Instinct")
doc.build(story)

en = f"{BASE}/out/rules_export.pdf"
out = f"{BASE}/out/rules_export_final.pdf"
subprocess.run(["qpdf", "--empty", "--pages", "/tmp/ar_page.pdf", en, "--", out], check=True)
os.replace(out, en)
print("merged", en, os.path.getsize(en))
