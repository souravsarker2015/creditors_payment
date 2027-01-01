"""The FPDF every PDF of the app is drawn with. Import it inside the function that draws: fpdf is heavy, and most requests never need it."""
from fpdf import FPDF


class PDF(FPDF):
    """fpdf2 2.9 forgets to say which font is on when the first words after set_font() are in the fallback font (Bangla): what came next in
    English was printed with the letters of the font before it, unreadable. So the font is said on the page before any text."""

    def _render_styled_text_line(self, *args, **kwargs):
        if self.current_font is not None and not self.current_font_is_set_on_page and not kwargs.get("prevent_font_change"):
            self._out(self._set_font_for_page(self.current_font, self.font_size_pt))
        return super()._render_styled_text_line(*args, **kwargs)
