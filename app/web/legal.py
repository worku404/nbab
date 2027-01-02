"""Privacy policy and terms pages. Edit the constants when your rules change."""

from flask import render_template

from app.web import _get_ui_lang, bp

LEGAL = {
    'updated': '2 January 2027',
    'owner': 'Worku Wondoson',
    'telegram': 'worku404',
    'min_age': 18,
    'refund_days': 7,
}


def _page(name: str):
    return render_template(f'legal/{name}.html', ui_lang=_get_ui_lang(), legal=LEGAL)


@bp.route('/privacy')
def privacy_page():
    return _page('privacy')


@bp.route('/terms')
def terms_page():
    return _page('terms')
