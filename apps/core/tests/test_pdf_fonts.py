"""English after Bangla in a PDF can be read (core/pdfbase.py: a mistake of fpdf2 2.9 worked around)."""
import io

from django.test import SimpleTestCase
from pypdf import PdfReader

from apps.core.exports import FONTS
from apps.core.pdfbase import PDF


class FontTests(SimpleTestCase):
    def test_english_after_bangla(self):
        pdf = PDF()
        for family, style, name in (("Body", "", "NotoSans-Regular"), ("Body", "B", "NotoSans-Bold"), ("Bangla", "", "NotoSansBengali-Regular"), ("Bangla", "B", "NotoSansBengali-Bold")):
            pdf.add_font(family, style, str(FONTS / f"{name}.ttf"))
        pdf.set_fallback_fonts(["Bangla"], exact_match=False)
        pdf.set_text_shaping(True)
        pdf.add_page()
        pdf.set_font("Body", "B", 20)
        pdf.cell(0, 12, "A title", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Body", "", 12)
        pdf.cell(0, 10, "করিম", new_x="LMARGIN", new_y="NEXT")
        pdf.cell(0, 10, "Karim owes 500", new_x="LMARGIN", new_y="NEXT")
        self.assertIn("Karim owes 500", PdfReader(io.BytesIO(bytes(pdf.output()))).pages[0].extract_text())

    def test_every_pdf_of_the_app_uses_it(self):
        import re
        from pathlib import Path

        found = [str(p) for p in Path(__file__).resolve().parents[2].rglob("*.py") if "tests" not in p.parts and p.name != "pdfbase.py" and re.search(r"import FPDF|fpdf\.FPDF", p.read_text())]
        self.assertEqual(found, [])
