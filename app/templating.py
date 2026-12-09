from pathlib import Path

from fastapi.templating import Jinja2Templates

from .utils import fmt_dt

templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
templates.env.filters["dt"] = fmt_dt
