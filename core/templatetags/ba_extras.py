from django import template

register = template.Library()


@register.filter
def human_duration(value):
    """timedelta -> '1 day', '2 hours 30 minutes', '30 days'."""
    try:
        total = int(value.total_seconds())
    except AttributeError:
        return ""
    if total <= 0:
        return ""
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60
    parts = []
    if days:
        parts.append(f"{days} day{'s' if days != 1 else ''}")
    if hours:
        parts.append(f"{hours} hour{'s' if hours != 1 else ''}")
    if minutes and not days:
        parts.append(f"{minutes} minute{'s' if minutes != 1 else ''}")
    return " ".join(parts[:2])
