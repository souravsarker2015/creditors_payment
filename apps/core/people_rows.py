"""The list of people in partials/people_rows.html (a samity you run, a trip): what was posted, checked."""
from django.utils.translation import gettext as _

MOST_UNITS = 20


def posted(request, most=200):
    """([{"id", "name", "phone", "unit"}], what's wrong or ""). Rows without a name are left out."""
    out, seen = [], set()
    for raw, name, phone, unit in list(zip(*(request.POST.getlist(k) for k in ("id", "name", "phone", "unit"))))[:most]:
        name = " ".join(name.split())[:120]
        if not name:
            continue
        out.append({"id": raw if raw.isdecimal() and len(raw) < 12 else "", "name": name, "phone": phone.strip()[:20],
                    "unit": min(max(int(unit), 1), MOST_UNITS) if unit.isdecimal() and len(unit) < 4 else 1})
        if name.lower() in seen:
            return out, _("%(n)s is on the list twice.") % {"n": name}
        seen.add(name.lower())
    return out, "" if out else _("Write at least one name.")
