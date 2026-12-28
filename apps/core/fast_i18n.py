"""Django's i18n template tags, with {% translate "fixed words" %} looked up once per language instead of on every page.

A page has hundreds of them, and the answer never changes while the app runs. Everything else (a variable, a context or a filter
argument that comes from the page, {% blocktranslate %}) goes the usual way. Set in TEMPLATES → OPTIONS → libraries, so templates go on
saying {% load i18n %}.
"""
from django import template
from django.templatetags import i18n
from django.utils.translation import get_language

register = template.Library()
register.tags.update(i18n.register.tags)
register.filters.update(i18n.register.filters)


def _fixed(expression):
    """Nothing in it comes from the page: a text in quotes, and filters without arguments from the page."""
    if expression is None:
        return True
    if getattr(expression.var, "lookups", None) is not None:             # a variable of the page (a text has none)
        return False
    return not any(from_page for _func, args in expression.filters for from_page, _value in args)


class FixedTranslateNode(template.Node):
    """`node` asked once per language. Nothing here changes while a page is drawn but `said`: several pages may be drawn at the same time."""
    child_nodelists = ()

    def __init__(self, node, asvar):
        self.node, self.asvar, self.said = node, asvar, {}

    def render(self, context):
        key = (get_language(), context.autoescape)
        said = self.said.get(key)
        if said is None:
            said = self.said[key] = self.node.render(context)
        if self.asvar:
            context[self.asvar] = said
            return ""
        return said


@register.tag("translate")
@register.tag("trans")
def do_translate(parser, token):
    node = i18n.do_translate(parser, token)
    if _fixed(node.filter_expression) and _fixed(node.message_context):
        asvar, node.asvar = node.asvar, None
        return FixedTranslateNode(node, asvar)
    return node
