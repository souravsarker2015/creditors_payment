"""Django's i18n template tags, with {% translate "fixed words" %} looked up once per language instead of on every page.

A page has hundreds of them, and the answer never changes while the app runs. {% blocktranslate %} keeps its text put together (Django does
it again each time) and, without a plural, its translation. Everything else (a variable, a context or a filter argument that comes from
the page) goes the usual way. Set in TEMPLATES → OPTIONS → libraries, so templates go on
saying {% load i18n %}.
"""
from decimal import Decimal

from django import template
from django.template.base import render_value_in_context
from django.templatetags import i18n
from django.utils.safestring import SafeString
from django.utils.translation import get_language, gettext, ngettext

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


class KeptBlockNode(i18n.BlockTranslateNode):
    """The same as Django's, with the text and the names in it worked out once."""

    def keep(self):
        self.one, self.names = self.render_token_list(self.singular)
        self.many = None
        if self.plural and self.countervar and self.counter:
            self.many, more = self.render_token_list(self.plural)
            self.names = [*self.names, *more]
        self.names, self.said = tuple(dict.fromkeys(self.names)), {}
        return self

    def render(self, context, nested=False):
        if nested or self.message_context:
            return super().render(context, nested)
        with context.update({var: val.resolve(context) for var, val in self.extra_context.items()}):
            if self.many is None:
                lang = get_language()
                text = self.said.get(lang)
                if text is None:
                    text = self.said[lang] = gettext(self.one)
            else:
                count = self.counter.resolve(context)
                if not isinstance(count, (Decimal, float, int)):
                    raise template.TemplateSyntaxError("%r argument to %r tag must be a number." % (self.countervar, self.tag_name))
                context[self.countervar] = count
                text = ngettext(self.one, self.many, count)
            missing = context.template.engine.string_if_invalid
            data = {}
            for name in self.names:
                value = context[name] if name in context else missing % name if "%s" in missing else missing
                data[name] = value if type(value) is SafeString else render_value_in_context(value, context)
        try:
            text %= data
        except (KeyError, ValueError):                                   # a broken translation: Django shows the English
            return super().render(context)
        if self.asvar:
            context[self.asvar] = SafeString(text)
            return ""
        return text


@register.tag("blocktranslate")
@register.tag("blocktrans")
def do_block_translate(parser, token):
    node = i18n.do_block_translate(parser, token)
    node.__class__ = KeptBlockNode
    return node.keep()


@register.tag("translate")
@register.tag("trans")
def do_translate(parser, token):
    node = i18n.do_translate(parser, token)
    if _fixed(node.filter_expression) and _fixed(node.message_context):
        asvar, node.asvar = node.asvar, None
        return FixedTranslateNode(node, asvar)
    return node
