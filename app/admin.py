"""The Users page: the admin creates and deletes accounts."""
import functools

from flask import Blueprint, abort, g, render_template, request

from . import users
from .auth import login_required

bp = Blueprint("admin", __name__, url_prefix="/users")


def admin_required(view):
    @functools.wraps(view)
    @login_required
    def wrapped(*args, **kwargs):
        if not g.user["is_admin"]:
            abort(403)
        return view(*args, **kwargs)

    return wrapped


@bp.get("")
@admin_required
def index():
    return render_template("users.html", users=users.with_track_counts())


@bp.get("/new")
@admin_required
def new():
    return render_template("partials/_user_dialog.html")


@bp.post("")
@admin_required
def create():
    username = request.form.get("username", "").strip()
    try:
        link = users.create_invite(users.add(username))
    except ValueError as err:
        return render_template("partials/_user_dialog.html", username=username, error=str(err))
    return render_template("partials/_user_dialog.html", username=username, link=link,
                           days=users.INVITE_LIFETIME.days)


@bp.delete("/<int:user_id>")
@admin_required
def delete(user_id):
    if user_id == g.user["id"]:
        abort(409)  # would leave nobody able to manage users
    users.delete(user_id)
    return ""  # HTMX swaps the row out with nothing
