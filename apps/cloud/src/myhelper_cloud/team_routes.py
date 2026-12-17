from html import escape
import re

from fastapi import HTTPException, Request
from fastapi.responses import RedirectResponse

from myhelper_cloud.teams import TeamError


def register_team_routes(app, teams, session, fields, page, form, limit, device_metadata):
    @app.exception_handler(TeamError)
    async def team_error(_request, error):
        response = page("Team request unavailable", f"<p>{escape(str(error))}</p><a href='/teams'>Teams</a>")
        response.status_code = error.status
        return response

    def back(path="/teams"):
        return RedirectResponse(path, status_code=303)

    def hidden(name, value):
        return f"<input type='hidden' name='{name}' value='{escape(value, quote=True)}'>"

    def invite_code(data):
        code = data.get("code", "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", code):
            raise HTTPException(404, "Invitation unavailable")
        return code

    @app.get("/teams")
    def list_teams(request: Request):
        user = session(request)
        links = "".join(f"<li><a href='/teams/{t['id']}'>{escape(t['name'])}</a>"
                        f"{' · owner' if t['is_owner'] else ''}</li>" for t in teams.list(user["owner"]))
        create = form("/teams/create", user["csrf"], "<label>Team name <input name='name' maxlength='80' required></label><button>Create team</button>")
        join = form("/teams/join/inspect", user["csrf"], "<label>Invitation code <input name='code' maxlength='43' required></label><button>Inspect invitation</button>")
        return page("Teams", f"<p>Read-only device metadata is shared only after device-owner approval.</p><section><ul>{links}</ul></section>"
                    f"<section><h2>Create team</h2>{create}</section><section><h2>Join team</h2>{join}</section>")

    @app.post("/teams/create")
    async def create(request: Request):
        limit(request, "team-create", 20)
        user, data = await fields(request)
        return back("/teams/" + teams.create(user["owner"], data.get("name", "")))

    @app.post("/teams/join/inspect")
    async def inspect(request: Request):
        limit(request, "team-join", 30)
        user, data = await fields(request)
        code = invite_code(data)
        name = teams.inspect_invite(code)
        content = f"<p>Join <strong>{escape(name)}</strong>? Your devices remain private until you share them.</p>"
        return page("Confirm team invitation", form("/teams/join", user["csrf"], content + hidden("code", code) + "<button>Join team</button>"))

    @app.post("/teams/join")
    async def join(request: Request):
        limit(request, "team-join", 30)
        user, data = await fields(request)
        return back("/teams/" + teams.join(invite_code(data), user["owner"]))

    @app.get("/teams/{team_id}")
    def team_detail(request: Request, team_id: str):
        user = session(request)
        team = teams.detail(team_id, user["owner"])
        csrf, tid = user["csrf"], hidden("team", team_id)
        body = (f"<p>Member reference: {escape(team['member_id'])}</p><p>Members: {team['member_count']}</p>"
                "<p><a href='/'>Manage your device sharing on the dashboard</a></p><section><h2>Shared devices</h2>")
        for device in team["devices"]:
            body += f"<article><h3>{escape(device['name'])}</h3>{device_metadata(device)}</article>"
        if not team["devices"]:
            body += "<p>No devices shared.</p>"
        body += "</section>"
        if team["is_owner"]:
            body += "<section><h2>Membership</h2>"
            for member in team["members"]:
                body += f"<p>{escape(member['id'])} · {'Owner' if member['is_owner'] else 'Member'}</p>"
                if not member["is_owner"]:
                    body += form("/teams/remove", csrf, tid + hidden("member", member["id"]) + "<button>Remove member</button>")
            body += form("/teams/invite", csrf, tid + "<button>Create 24-hour invitation</button>")
            for invite in team["invites"]:
                body += form("/teams/invite/cancel", csrf, tid + hidden("invite", invite["id"]) + "<button>Cancel pending invitation</button>")
            body += "</section>" + form("/teams/delete", csrf, tid +
                "<label>Type the team name to delete <input name='confirmation' required maxlength='80'></label><button>Delete team</button>")
        else:
            body += form("/teams/leave", csrf, tid + "<button>Leave team and stop sharing</button>")
        return page(team["name"], body)

    @app.post("/teams/invite")
    async def invite(request: Request):
        user, data = await fields(request)
        code = teams.invite(data.get("team", ""), user["owner"])
        return page("Invitation created", f"<p>Copy this single-use code to the intended member. It expires in 24 hours.</p>"
                    f"<p><code>{escape(code)}</code></p><a href='/teams'>Teams</a>")

    @app.post("/teams/invite/cancel")
    async def cancel(request: Request):
        user, data = await fields(request)
        if not teams.cancel_invite(data.get("team", ""), user["owner"], data.get("invite", "")):
            raise HTTPException(404, "Invitation unavailable")
        return back("/teams/" + data["team"])

    @app.post("/teams/remove")
    async def remove(request: Request):
        user, data = await fields(request)
        if not teams.remove(data.get("team", ""), user["owner"], data.get("member", "")):
            raise HTTPException(404, "Member unavailable")
        return back("/teams/" + data["team"])

    @app.post("/teams/leave")
    async def leave(request: Request):
        user, data = await fields(request)
        teams.leave(data.get("team", ""), user["owner"])
        return back()

    @app.post("/teams/delete")
    async def delete(request: Request):
        user, data = await fields(request)
        teams.delete(data.get("team", ""), user["owner"], data.get("confirmation", ""))
        return back()

    @app.post("/teams/share")
    async def share(request: Request):
        user, data = await fields(request)
        if data.get("enabled") not in ("yes", "no"):
            raise HTTPException(422, "Invalid sharing choice")
        teams.share(data.get("team", ""), user["owner"], data.get("device", ""), data["enabled"] == "yes")
        return back("/")
