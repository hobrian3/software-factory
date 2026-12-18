import humanize


def label(cents):
    return f"{humanize.intcomma(cents)} cents"
