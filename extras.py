"""Optional helpers that live in their own folders: freqtrade (second opinion) and docling (PDF reader)."""
import asyncio
import json
import os
import re
import secrets
import time
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).parent
FREQ = ROOT / ".venv-freqtrade" / "Scripts" / "python.exe"
DOC = ROOT / ".venv-docling" / "Scripts" / "python.exe"
MODELS = ROOT / "data" / "docling-models"
REPORTS = ROOT / "data" / "reports"
MAX_PDF = 40 * 1024 * 1024
MAX_PAGES = 60
freq_lock = asyncio.Lock()
pdf_lock = asyncio.Lock()
jobs: dict = {}


class Problem(Exception):
    """A message that can be shown to the person as it is."""


async def run(args, seconds, env=None):
    p = await asyncio.create_subprocess_exec(*map(str, args), stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                                             env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1", "HF_HUB_OFFLINE": "1", "HF_HUB_DISABLE_TELEMETRY": "1", **(env or {})}, cwd=ROOT)
    try:
        out, err = await asyncio.wait_for(p.communicate(), seconds)
    except BaseException:
        if p.returncode is None:
            p.kill()
            await p.wait()
        raise
    return p.returncode, out.decode("utf-8", "replace"), re.sub(r"\x1b\[[0-9;]*m", "", err.decode("utf-8", "replace"))


async def freqtrade(exchange, pair, rows, rule, params, warm, start_ms, cost) -> dict:
    """The same rule and candles in freqtrade. It has one cost setting, so fee and slippage are added together."""
    if not FREQ.exists():
        raise Problem("freqtrade is not installed. Run setup.bat")
    if freq_lock.locked():
        raise Problem("A freqtrade check is already running")
    async with freq_lock:
        work = ROOT / "data" / "freqtrade"
        (work / "data").mkdir(parents=True, exist_ok=True)
        end, close = rows[-1][0] + 86_400_000, rows[-1][4]
        # freqtrade sells what is left at the OPEN of its last candle. This closing marker makes that the real last close.
        rows = [*rows, [end, close, close, close, close, rows[-1][5]]]
        df = pd.DataFrame(rows, columns=["date", "open", "high", "low", "close", "volume"])
        df["date"] = pd.to_datetime(df["date"], unit="ms", utc=True)
        await asyncio.to_thread(df.to_feather, work / "data" / f"{pair.replace('/', '_')}-1d.feather")
        # it also skips its first candle, so it starts one day earlier to make both begin on the same day
        job = {"work": str(work), "exchange": exchange, "pair": pair, "rule": rule, "params": params, "warm": warm, "fee": cost,
               "timerange": f"{start_ms // 1000 - 86_400}-{end // 1000 + 86_400}"}
        try:
            code, out, err = await run([FREQ, ROOT / "tools" / "freq_run.py"], 170, {"RULE_JOB": json.dumps(job)})
        except TimeoutError:
            raise Problem("freqtrade took too long and was stopped") from None
        found = re.search(r"^RESULT(\{.*\})", out, re.M)
        if code or not found:
            last = [x for x in err.strip().splitlines() if x.strip()][-1:] or ["no message"]
            raise Problem(f"freqtrade stopped: {last[0][:200]}")
        return json.loads(found[1])


async def read_pdf(job: str, first: int, last: int):
    j = jobs[job]
    pdf, out = REPORTS / f"{job}.pdf", REPORTS / f"{job}.json"
    try:
        async with pdf_lock:
            j["state"], j["started"] = "reading", int(time.time() * 1000)
            code, _, err = await run([DOC, ROOT / "tools" / "pdf_run.py", pdf, out, first, last, MODELS], 900)
        if code:
            last_line = [x for x in err.strip().splitlines() if x.strip()][-1:] or ["no message"]
            raise Problem(f"The PDF could not be read: {last_line[0][:200]}")
        data = {**json.loads(out.read_text(encoding="utf-8")), "name": j["name"], "read": int(time.time() * 1000)}
        out.write_text(json.dumps(data), encoding="utf-8")
        j.update(state="done")
    except TimeoutError:
        j.update(state="failed", error="Reading took more than 15 minutes and was stopped. Try fewer pages")
    except Problem as e:
        j.update(state="failed", error=str(e))
    except Exception as e:
        j.update(state="failed", error=f"The PDF could not be read ({type(e).__name__})")
    finally:
        pdf.unlink(missing_ok=True)  # only the text is kept


def start_pdf(name: str, body: bytes, first: int, last: int) -> str:
    if not DOC.exists() or not MODELS.exists():
        raise Problem("The PDF reader is not installed. Run setup.bat")
    if b"%PDF-" not in body[:1024]:
        raise Problem("That file is not a PDF")
    if not 1 <= first <= last or last - first + 1 > MAX_PAGES:
        raise Problem(f"Choose up to {MAX_PAGES} pages, for example 1 to 20")
    if any(j["state"] in ("waiting", "reading") for j in jobs.values()):
        raise Problem("Another PDF is still being read")
    REPORTS.mkdir(parents=True, exist_ok=True)
    job = secrets.token_hex(8)
    (REPORTS / f"{job}.pdf").write_bytes(body)
    jobs[job] = {"state": "waiting", "name": re.sub(r"[^\w .()-]", "_", name)[:100] or "report.pdf", "started": int(time.time() * 1000)}
    jobs[job]["task"] = asyncio.create_task(read_pdf(job, first, last))
    return job


def reports() -> list:
    out = []
    for f in REPORTS.glob("*.json") if REPORTS.exists() else []:
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            out.append({"id": f.stem, "name": d["name"], "read": d["read"], "pages": len(d["pages"])})
        except (ValueError, KeyError):
            continue
    return sorted(out, key=lambda r: -r["read"])


def report(id_: str) -> dict | None:
    f = REPORTS / f"{id_}.json"
    return json.loads(f.read_text(encoding="utf-8")) if re.fullmatch(r"[0-9a-f]{16}", id_) and f.exists() else None
