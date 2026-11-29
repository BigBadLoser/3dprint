# belt_tuner_web: Moonraker component that serves the belt tuner page at
#   http://<printer>/server/belt_tuner
#
#   [belt_tuner_web]
#   #path:    the page, default web/index.html next to this component's
#             real file
#
# The page itself talks to the Klipper plugin through Moonraker's
# /printer/belt_tuner/* endpoints.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import pathlib

DEFAULT_PAGE = pathlib.Path(__file__).resolve().parent.parent / "web" / "index.html"


class BeltTunerWeb:
    def __init__(self, config):
        self.server = config.get_server()
        self.page = pathlib.Path(
            config.get("path", str(DEFAULT_PAGE))).expanduser()
        kw = dict(wrap_result=False, content_type="text/html; charset=UTF-8")
        try:
            from ..common import RequestType, TransportType
            self.server.register_endpoint(
                "/server/belt_tuner", RequestType.GET, self._page,
                transports=TransportType.HTTP, auth_required=False, **kw)
        except ImportError:     # Moonraker before the 2023 API rework
            self.server.register_endpoint(
                "/server/belt_tuner", ["GET"], self._page,
                transports=["http"], **kw)

    async def _page(self, web_request):
        # read every time: a git pull updates the page without a restart
        try:
            return self.page.read_text(encoding="utf-8")
        except OSError as e:
            raise self.server.error("belt tuner page: %s" % e, 404)


def load_component(config):
    return BeltTunerWeb(config)
