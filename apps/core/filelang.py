"""The language of a downloaded file, apart from the app's: whoever uses the app in English can still send a Bangla PDF.

Every Download menu asks "The file is in: বাংলা | English" and sends it along (?file_lang=bn). What was picked is remembered
(UserProfile.file_lang), so the small download buttons without a menu follow it too. Until something is picked, a file is in the app's
language. The farm and Productivity follow only what is in the address: their files aren't made by exports.py.

FileLanguageMiddleware turns the language on for that one request, so all of the file is in it: titles, columns, the filters in words,
the days, and in Bangla the figures (exports.Report.speak).
"""
from django.utils import translation

LANGUAGES = [("bn", "বাংলা"), ("en", "English")]
KNOWN = dict(LANGUAGES)
OTHERS = {"business", "work"}                       # namespaces with files of their own kind
ALWAYS = {"card_export", "card_merchant_export"}    # pages that are only a file, without ?export=


def now():
    """The language that's on: "bn" or "en"."""
    return "bn" if (translation.get_language() or "").startswith("bn") else "en"


def other(lang):
    return "en" if lang == "bn" else "bn"


def usual(user):
    """The language this person's files are in when nothing else is said."""
    profile = getattr(user, "profile", None) if user.is_authenticated else None
    kept = profile.file_lang if profile else ""
    return kept if kept in KNOWN else now()


def asked(request):
    """The language in the address, or "" ."""
    said = request.GET.get("file_lang", "") or request.POST.get("file_lang", "")
    return said if said in KNOWN else ""


class FileLanguageMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        before = translation.get_language()
        try:
            return self.get_response(request)
        finally:
            if getattr(request, "file_lang", ""):
                translation.activate(before)

    def process_view(self, request, view, args, kwargs):
        match = request.resolver_match
        if request.method != "GET" or not request.user.is_authenticated or not (request.GET.get("export") or match.url_name in ALWAYS):
            return
        said = asked(request)
        if not said and OTHERS & set(match.namespaces):
            return
        if said and said != usual(request.user) and "theirs" not in request.GET:         # one person's own language isn't yours
            type(request.user.profile).objects.filter(user=request.user).update(file_lang=said)
            request.user.profile.file_lang = said
        request.file_lang = said or usual(request.user)
        translation.activate(request.file_lang)
