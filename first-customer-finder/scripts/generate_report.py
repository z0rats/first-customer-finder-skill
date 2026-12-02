#!/usr/bin/env python3
"""Generate a standalone First Customer Finder HTML report (and optional CSV) from JSON."""

from __future__ import annotations

import argparse
import csv
import html
import io
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

STALE_THRESHOLD_DAYS = 365


DIMENSIONS = {
    "pain_strength": "Pain strength",
    "product_fit": "Product fit",
    "timing": "Timing",
    "reachability": "Reachability",
    "evidence_quality": "Evidence quality",
}

# Percentage weights from references/research-framework.md; they sum to 100.
WEIGHTS = {
    "pain_strength": 25,
    "product_fit": 25,
    "timing": 20,
    "reachability": 15,
    "evidence_quality": 15,
}

# Undated evidence cannot support a strong timing score (research-framework.md).
UNDATED_TIMING_CAP = 2

CSV_COLUMNS = [
    "rank", "name", "type", "stage", "score", "confidence", "target_role", "role_basis",
    "contact_url", "suggested_channel", "pain_signal", "evidence", "why_fit", "why_now",
    "source_title", "source_url", "source_type", "signal_date", "checked_at",
    "opener", "caution", *DIMENSIONS,
]

TOOLBAR_SCRIPT = """
(function(){
  var list = document.getElementById('prospectsList');
  if(!list) return;
  var cards = Array.prototype.slice.call(list.querySelectorAll('.prospect'));
  var searchInput = document.getElementById('searchInput');
  var stageFilter = document.getElementById('stageFilter');
  var sourceFilter = document.getElementById('sourceFilter');
  var minScore = document.getElementById('minScore');
  var sortSelect = document.getElementById('sortSelect');
  var resetBtn = document.getElementById('resetFilters');
  var resultCount = document.getElementById('resultCount');
  var noResults = document.getElementById('noResults');
  var total = cards.length;
  if(!searchInput || !stageFilter || !sourceFilter || !minScore || !sortSelect) return;

  function sortCards(list){
    var mode = sortSelect.value;
    return list.slice().sort(function(a, b){
      if(mode === 'name-asc') return a.dataset.name.localeCompare(b.dataset.name);
      var sa = Number(a.dataset.score), sb = Number(b.dataset.score);
      return mode === 'score-asc' ? sa - sb : sb - sa;
    });
  }

  function apply(){
    var q = searchInput.value.trim().toLowerCase();
    var stage = stageFilter.value;
    var source = sourceFilter.value;
    var min = Number(minScore.value) || 0;
    var visible = 0;
    sortCards(cards).forEach(function(card, i){
      var matches = Number(card.dataset.score) >= min
        && (!stage || card.dataset.stage === stage)
        && (!source || card.dataset.source === source)
        && (!q || card.dataset.name.toLowerCase().indexOf(q) !== -1);
      card.style.display = matches ? '' : 'none';
      card.style.order = String(i);
      if(matches){
        visible += 1;
        var rank = card.querySelector('.rank');
        if(rank) rank.textContent = String(visible).padStart(2, '0');
      }
    });
    if(resultCount) resultCount.textContent = 'Showing ' + visible + ' of ' + total + ' prospects';
    if(noResults) noResults.style.display = visible ? 'none' : '';
  }

  [searchInput, stageFilter, sourceFilter, minScore, sortSelect].forEach(function(el){
    el.addEventListener('input', apply);
    el.addEventListener('change', apply);
  });
  if(resetBtn){
    resetBtn.addEventListener('click', function(){
      searchInput.value = '';
      stageFilter.value = '';
      sourceFilter.value = '';
      minScore.value = '0';
      sortSelect.value = 'score-desc';
      apply();
    });
  }
  apply();
})();
"""


def esc(value: Any) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def clamp(value: Any, maximum: int = 100) -> int:
    try:
        number = round(float(value))
    except (TypeError, ValueError):
        number = 0
    return max(0, min(maximum, number))


def items(value: Any) -> list[Any]:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def safe_url(value: Any) -> str:
    raw = str(value or "").strip()
    parsed = urlparse(raw)
    return esc(raw) if parsed.scheme in {"http", "https"} and parsed.netloc else "#"


def stage_class(stage: Any) -> str:
    value = str(stage or "").lower()
    if "high" in value:
        return "hot"
    if "problem" in value or "trigger" in value:
        return "warm"
    return "cool"


def confidence_class(confidence: Any) -> str:
    value = str(confidence or "").lower()
    if "high" in value:
        return "hot"
    if "low" in value:
        return "cool"
    return "warm"


def score_band(score: int) -> str:
    if score >= 80:
        return "Strong candidate"
    if score >= 65:
        return "Promising"
    return "Needs validation"


def parse_date(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value or "").strip()[:10])
    except ValueError:
        return None


def is_stale(signal_date: Any, generated_at: Any) -> bool:
    signal = parse_date(signal_date)
    generated = parse_date(generated_at)
    if signal is None or generated is None:
        return False
    return (generated - signal).days > STALE_THRESHOLD_DAYS


def dimension_value(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return max(0.0, min(5.0, number)) if number == number else None


def derive_score(prospect: dict[str, Any]) -> int | None:
    """Weighted 0-100 score from the five 0-5 dimensions, or None if any is missing."""
    dimensions = prospect.get("dimensions")
    if not isinstance(dimensions, dict):
        return None
    total = 0.0
    for key, weight in WEIGHTS.items():
        value = dimension_value(dimensions.get(key))
        if value is None:
            return None
        total += value / 5 * weight
    return int(total + 0.5)


def apply_derived_scores(data: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of the report whose prospect scores follow their dimensions.

    A model-written `score` can silently disagree with its own breakdown, so the
    dimensions win whenever all five are present. Otherwise `score` is kept as given.
    """
    prospects = []
    for prospect in items(data.get("prospects")):
        if isinstance(prospect, dict):
            derived = derive_score(prospect)
            if derived is not None:
                prospect = {**prospect, "score": derived}
        prospects.append(prospect)
    return {**data, "prospects": prospects}


def collect_warnings(data: dict[str, Any]) -> list[str]:
    warnings = []
    for index, prospect in enumerate(items(data.get("prospects")), 1):
        if not isinstance(prospect, dict):
            continue
        label = str(prospect.get("name") or f"Prospect {index}")
        derived = derive_score(prospect)
        if derived is None:
            warnings.append(f"{label}: incomplete dimensions, using the supplied score unchecked")
            continue
        if "score" in prospect and clamp(prospect.get("score")) != derived:
            warnings.append(
                f"{label}: supplied score {clamp(prospect.get('score'))} replaced by {derived} derived from dimensions"
            )
        timing = dimension_value(prospect["dimensions"].get("timing"))
        if parse_date(prospect.get("signal_date")) is None and timing is not None and timing > UNDATED_TIMING_CAP:
            warnings.append(
                f"{label}: no valid signal_date but timing is {timing:g}/5 (undated evidence should be <= {UNDATED_TIMING_CAP})"
            )
    return warnings


def csv_cell(value: Any) -> str:
    """Neutralize spreadsheet formulas: apps may execute them even inside quoted CSV fields."""
    text = "" if value is None else str(value)
    if text.lstrip().startswith(("=", "+", "-", "@")) or text.startswith(("\t", "\r", "\n")):
        return "'" + text
    return text


def build_csv(data: dict[str, Any]) -> str:
    rows = []
    shortlist = [x for x in items(apply_derived_scores(data).get("prospects")) if isinstance(x, dict)]
    for index, prospect in enumerate(shortlist, 1):
        dimensions = prospect.get("dimensions") if isinstance(prospect.get("dimensions"), dict) else {}
        row = {**prospect, **{key: dimensions.get(key) for key in DIMENSIONS}, "rank": index}
        for key in ("source_url", "contact_url"):
            if safe_url(row.get(key)) == "#":
                row[key] = ""
        rows.append([csv_cell(row.get(column)) for column in CSV_COLUMNS])
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(CSV_COLUMNS)
    writer.writerows(rows)
    return out.getvalue()


def render_dimensions(data: dict[str, Any]) -> str:
    cells = "".join(
        f"<div><dt>{esc(label)}</dt><dd>{clamp(data.get(key, 0), 5)} of 5</dd></div>"
        for key, label in DIMENSIONS.items()
    )
    return f'<dl class="dims">{cells}</dl>'


def render_filter_options(prospects: list[dict[str, Any]], key: str, default: str) -> str:
    seen: dict[str, None] = {}
    for prospect in prospects:
        value = str(prospect.get(key) or default).strip()
        if value:
            seen.setdefault(value, None)
    return "".join(f'<option value="{esc(v)}">{esc(v)}</option>' for v in sorted(seen))


def render_prospect(prospect: dict[str, Any], index: int, generated_at: Any) -> str:
    score = clamp(prospect.get("score"))
    source = safe_url(prospect.get("source_url"))
    name = esc(prospect.get("name", f"Prospect {index}"))
    stage = esc(prospect.get("stage", "Potential fit"))
    source_type = esc(prospect.get("source_type", "Public source"))
    confidence = str(prospect.get("confidence") or "").strip()
    confidence_badge = (
        f'<span class="badge {confidence_class(confidence)}">Confidence: {esc(confidence)}</span>'
        if confidence
        else ""
    )
    stale_badge = (
        '<span class="badge stale">Stale · confirm relevance</span>'
        if is_stale(prospect.get("signal_date"), generated_at)
        else ""
    )
    role = str(prospect.get("target_role") or "").strip()
    basis = str(prospect.get("role_basis") or "").strip()
    who_html = f"Who: {esc(role)}{f' ({esc(basis)})' if basis else ''}" if role else ""
    channel_html = "<br>".join(
        part for part in (esc(prospect.get("suggested_channel") or ""), who_html) if part
    )
    contact = safe_url(prospect.get("contact_url"))
    contact_html = (
        f'<p class="contact"><a href="{contact}" target="_blank" rel="noreferrer">Verified contact route</a></p>'
        if contact != "#"
        else ""
    )
    checked = str(prospect.get("checked_at") or "").strip()
    checked_html = f" · checked {esc(checked)}" if checked else ""
    rows = "".join(
        f"<dt>{esc(label)}</dt><dd>{value}</dd>"
        for label, value in (
            ("Why it fits", esc(prospect.get("why_fit") or "")),
            ("Why now", esc(prospect.get("why_now") or "")),
            ("Channel", channel_html),
            ("Caution", esc(prospect.get("caution") or "Confirm current relevance before outreach.")),
        )
        if value
    )
    opener = prospect.get("opener")
    opener_html = (
        '      <div class="opener">\n'
        '        <p class="label">Suggested opener, draft only and never sent automatically</p>\n'
        f"        <p>{esc(opener)}</p>\n"
        "      </div>"
        if opener
        else ""
    )
    signal = prospect.get("pain_signal")
    signal_html = f'<p class="signal">{esc(signal)}</p>' if signal else ""
    dimensions = prospect.get("dimensions") if isinstance(prospect.get("dimensions"), dict) else {}
    evidence_html = f"""        <p>{esc(prospect.get('evidence', ''))}</p>
        <p class="source">{source_type} · {esc(prospect.get('signal_date', 'Date unavailable'))}{checked_html}
          <span aria-hidden="true">·</span>
          <a href="{source}" target="_blank" rel="noreferrer">{esc(prospect.get('source_title', 'Open original source'))}</a>
        </p>
        {render_dimensions(dimensions)}"""
    badges = " ".join(part for part in (confidence_badge, stale_badge) if part)
    return f"""
    <article class="prospect" data-score="{score}" data-stage="{stage}" data-source="{source_type}" data-name="{name}">
      <header class="p-head">
        <div>
          <h3>{name}</h3>
          <p class="sub"><span class="rank">{index:02d}</span>{esc(prospect.get('type', 'Public prospect'))} <span aria-hidden="true">·</span> <span class="badge {stage_class(prospect.get('stage'))}">{stage}</span> {badges}</p>
        </div>
        <div class="score" aria-label="Fit score {score} out of 100"><b class="num">{score}</b><span>{esc(score_band(score))}</span></div>
      </header>
      {signal_html}
      <dl class="kv">{rows}</dl>
      {contact_html}
{opener_html}
      <details class="screen-only">
        <summary>Evidence and score breakdown</summary>
{evidence_html}
      </details>
      <div class="print-only">
        <p class="label">Evidence and score breakdown</p>
{evidence_html}
      </div>
    </article>"""


def render_pattern(pattern: dict[str, Any], _index: int) -> str:
    return (
        f'<div class="pattern"><b class="num">{clamp(pattern.get("count"), 999)}</b>'
        f"<div><h3>{esc(pattern.get('title', 'Repeated signal'))}</h3>"
        f"<p>{esc(pattern.get('insight', ''))}</p></div></div>"
    )


def render_rejected(rejected: list[dict[str, Any]]) -> str:
    return "".join(
        f"<li><strong>{esc(item.get('name', 'Unnamed'))}</strong> — {esc(item.get('reason', ''))}</li>"
        for item in rejected
    )


REPORT_CSS = """
:root{--bg:#f6f5f2;--sheet:#fff;--ink:#18181a;--ink2:#54545b;--ink3:#86868d;--line:#ecebe7;--tint:#f4f3ef;--accent:#2f5d50;--link-line:#cfcfca;
  --shadow:0 1px 2px rgba(20,20,20,.04),0 12px 40px -12px rgba(20,20,20,.08);
  --sans:ui-sans-serif,-apple-system,BlinkMacSystemFont,"Segoe UI",Inter,Roboto,"Helvetica Neue",Arial,sans-serif}
@media(prefers-color-scheme:dark){:root{--bg:#121211;--sheet:#1a1a19;--ink:#ecebe7;--ink2:#a8a7a1;--ink3:#8a8983;--line:rgba(255,255,255,.07);--tint:#222220;--accent:#93b5a6;--link-line:#4a4a46;--shadow:0 1px 2px rgba(0,0,0,.3)}}
*{box-sizing:border-box}
html{-webkit-font-smoothing:antialiased;-moz-osx-font-smoothing:grayscale}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.6 var(--sans)}
a{color:var(--ink);text-decoration:underline;text-decoration-color:var(--link-line);text-underline-offset:3px}
a:hover{text-decoration-color:currentColor}
a:focus-visible,summary:focus-visible,button:focus-visible,input:focus-visible,select:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.skip{position:absolute;left:-9999px}.skip:focus{left:16px;top:16px;z-index:9;background:var(--sheet);color:var(--ink);padding:10px;border-radius:10px}
.num{font-variant-numeric:tabular-nums}
.sheet{max-width:880px;margin:40px auto 64px;background:var(--sheet);border-radius:28px;box-shadow:var(--shadow);padding:72px 80px 56px}
.meta{color:var(--ink3);font-size:13px;margin:0}
h1{font-weight:300;font-size:clamp(32px,5vw,46px);line-height:1.08;letter-spacing:-.035em;margin:18px 0 22px;max-width:15em}
.verdict{font-size:18px;line-height:1.6;color:var(--ink2);max-width:36em;margin:0}
.facts{display:grid;grid-template-columns:repeat(4,1fr);gap:16px;margin:48px 0 0;padding:22px 0;border-top:1px solid var(--line);border-bottom:1px solid var(--line)}
.facts dt,.kv dt,.steps dt,.dims dt,.label,.eyebrow{color:var(--ink3);font-size:13px;font-weight:400}
.facts dd{margin:4px 0 0;font-weight:500}
.top{display:flex;justify-content:space-between;align-items:flex-end;gap:32px;margin:56px 0 0}
.top h2{font-weight:400;font-size:28px;line-height:1.2;letter-spacing:-.025em;margin:6px 0 8px}
.top p{margin:0;color:var(--ink2);max-width:32em}
.top .big{font-weight:300;font-size:64px;line-height:1;letter-spacing:-.05em;color:var(--accent)}
section.block{margin-top:80px}
.eyebrow{margin:0}
h2.section{font-weight:400;font-size:26px;line-height:1.2;letter-spacing:-.025em;margin:8px 0 6px}
.note{color:var(--ink3);font-size:14px;margin:0 0 12px;max-width:40em}
.prospects{display:flex;flex-direction:column}
.prospect{padding:36px 0;border-bottom:1px solid var(--line);break-inside:avoid;page-break-inside:avoid}
.prospect:last-child{border-bottom:0}
.p-head{display:flex;justify-content:space-between;gap:24px;align-items:baseline}
.p-head h3{font-weight:500;font-size:20px;line-height:1.3;letter-spacing:-.02em;margin:0}
.sub{color:var(--ink3);font-size:13px;margin:4px 0 0}
.rank{position:absolute;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap;border:0}
.badge{margin-left:6px}
.badge.stale{color:#9a4d3c}
.score{text-align:right;white-space:nowrap}
.score b{font-weight:400;font-size:30px;line-height:1;letter-spacing:-.03em}
.score span{display:block;color:var(--ink3);font-size:12px;margin-top:6px}
.signal{font-size:17px;line-height:1.55;margin:18px 0 22px;max-width:38em}
.kv:empty{display:none}.p-head+.kv,.signal+.kv{margin-top:0}.kv{display:grid;grid-template-columns:120px 1fr;gap:10px 24px;margin:18px 0 0}
.kv dd{margin:0;color:var(--ink2);font-size:14px}
.kv dt{font-size:14px}
.contact{margin:14px 0 0;font-size:14px}
.opener{background:var(--tint);border-radius:16px;padding:18px 22px;margin:22px 0 0}
.opener p{margin:6px 0 0}.opener .label{margin:0}
details{margin-top:16px}
summary{cursor:pointer;color:var(--ink2);font-size:14px;list-style:none;display:inline-block}
summary::-webkit-details-marker{display:none}
summary::after{content:" +";color:var(--ink3)}
details[open] summary::after{content:" −"}
details p,.print-only p{color:var(--ink2);font-size:14px;margin:10px 0 0;max-width:42em}
.source{color:var(--ink3)}
.dims{display:flex;flex-wrap:wrap;gap:6px 28px;margin:12px 0 0}
.dims div{display:flex;gap:8px}.dims dd{margin:0;font-size:13px;color:var(--ink)}.dims dt{font-size:13px}
.patterns{margin-top:12px}
.pattern{display:grid;grid-template-columns:56px 1fr;gap:16px;padding:18px 0;border-top:1px solid var(--line);break-inside:avoid}
.pattern b{font-weight:300;font-size:28px;line-height:1}
.pattern h3{margin:0;font-size:15px;font-weight:500}
.pattern p{margin:2px 0 0;color:var(--ink2);font-size:14px}
.angle{font-weight:400;font-size:22px;line-height:1.4;letter-spacing:-.02em;margin:10px 0 22px;max-width:30em}
.steps{display:grid;grid-template-columns:repeat(3,1fr);gap:32px;border-top:1px solid var(--line);padding-top:20px;margin:0}
.steps dd{margin:4px 0 0;font-size:14px;color:var(--ink2)}
.limits{margin:10px 0 0;padding:0;list-style:none}
.limits li{padding:10px 0;border-top:1px solid var(--line);color:var(--ink2);font-size:14px}
.print-only{display:none}
.empty{color:var(--ink3);font-size:14px;padding:18px 0;margin:0}
footer{margin-top:56px;color:var(--ink3);font-size:12px}
.toolbar{border:1px solid var(--line);border-radius:16px;background:var(--tint);padding:14px 16px;margin:8px 0 4px}
.toolbar-row{display:flex;flex-wrap:wrap;gap:8px;align-items:center}
.toolbar input[type=search],.toolbar select,.toolbar input[type=number]{background:var(--sheet);border:1px solid var(--line);color:var(--ink);border-radius:10px;padding:8px 10px;font:14px/1.4 var(--sans)}
.toolbar input[type=search]{flex:1 1 180px;min-width:140px}
.score-filter{display:flex;align-items:center;gap:8px;color:var(--ink3);font-size:13px;white-space:nowrap}
.score-filter input{width:64px}
.toolbar button{background:transparent;border:1px solid var(--line);color:var(--ink2);border-radius:999px;padding:8px 12px;font:13px inherit;cursor:pointer}
.toolbar button:hover{color:var(--ink);border-color:var(--accent)}
.toolbar-status{margin:10px 2px 0;color:var(--ink3);font-size:12px}
#noResults{color:var(--ink3);padding:18px 0;margin:0}
@media screen and (max-width:760px){.sheet{margin:0;border-radius:0;box-shadow:none;padding:40px 22px}.facts,.steps{grid-template-columns:1fr 1fr;gap:16px}.kv{grid-template-columns:1fr;gap:2px}.kv dd{margin-bottom:10px}.top .big{font-size:48px}}
@page{margin:14mm}
@media print{
  :root{--bg:#fff;--sheet:#fff;--ink:#111;--ink2:#444;--ink3:#777;--line:#e2e2de;--tint:#f4f3ef;--accent:#2f5d50;--link-line:#bbb;--shadow:none}
  body{background:#fff;font-size:12.5px}
  .sheet{margin:0;max-width:none;padding:0;border-radius:0;box-shadow:none}
  section.block{margin-top:40px}
  .top,.opener,.pattern,.steps,.toolbar{break-inside:avoid}
  .eyebrow,h2.section,.note{break-after:avoid}
  .screen-only,.toolbar,.skip{display:none}.print-only{display:block;margin-top:10px}
  .prospect{padding:20px 0}
  .signal{font-size:14px;margin:10px 0 12px}
  .kv{gap:4px 20px}.kv dt,.kv dd{font-size:12px}
  .opener{padding:10px 14px;margin-top:12px;border-radius:10px;-webkit-print-color-adjust:exact;print-color-adjust:exact}
  details p,.print-only p{font-size:12px;margin-top:6px}
  .score b{font-size:24px}
}
"""


def build_html(data: dict[str, Any]) -> str:
    data = apply_derived_scores(data)
    prospects = [x for x in items(data.get("prospects")) if isinstance(x, dict)]
    patterns = [x for x in items(data.get("patterns")) if isinstance(x, dict)]
    rejected = [x for x in items(data.get("rejected")) if isinstance(x, dict)]
    scores = [clamp(x.get("score")) for x in prospects]
    high_intent = sum(1 for x in prospects if "high" in str(x.get("stage", "")).lower())
    average = round(sum(scores) / len(scores)) if scores else 0
    top = max(prospects, key=lambda x: clamp(x.get("score")), default={})
    plan = data.get("outreach_plan") if isinstance(data.get("outreach_plan"), dict) else {}
    limits = "".join(f"<li>{esc(x)}</li>" for x in items(data.get("limits")))
    generated_at = data.get("generated_at", "")
    prospect_html = "".join(render_prospect(x, i, generated_at) for i, x in enumerate(prospects, 1))
    pattern_html = "".join(render_pattern(x, i) for i, x in enumerate(patterns, 1))
    rejected_html = render_rejected(rejected)
    product_url = safe_url(data.get("product_url"))
    stage_options = render_filter_options(prospects, "stage", "Potential fit")
    source_options = render_filter_options(prospects, "source_type", "Public source")
    toolbar_html = f"""
      <div class="toolbar" role="search" aria-label="Filter and sort prospects">
        <div class="toolbar-row">
          <input type="search" id="searchInput" placeholder="Search name or company…" aria-label="Search prospects">
          <select id="stageFilter" aria-label="Filter by stage"><option value="">All stages</option>{stage_options}</select>
          <select id="sourceFilter" aria-label="Filter by source type"><option value="">All sources</option>{source_options}</select>
          <label class="score-filter">Min score <input type="number" id="minScore" min="0" max="100" value="0" aria-label="Minimum score"></label>
          <select id="sortSelect" aria-label="Sort by">
            <option value="score-desc">Score: high to low</option>
            <option value="score-asc">Score: low to high</option>
            <option value="name-asc">Name: A-Z</option>
          </select>
          <button type="button" id="resetFilters">Reset</button>
        </div>
        <p class="toolbar-status" id="resultCount" aria-live="polite"></p>
      </div>"""

    mode = str(data.get("mode") or "").strip()
    meta = ' <span aria-hidden="true">·</span> '.join(
        esc(part)
        for part in (
            "First Customer Finder",
            generated_at,
            f"{mode.capitalize()} mode" if mode else "",
        )
        if part
    )
    top_html = ""
    if top:
        top_html = f"""
  <section class="top">
    <div>
      <p class="eyebrow">Highest confidence prospect</p>
      <h2>{esc(top.get('name') or 'No qualified prospect')}</h2>
      <p>{esc(top.get('why_now') or top.get('pain_signal') or '')}</p>
    </div>
    <div class="big num">{clamp(top.get('score'))}</div>
  </section>"""
    plan_html = "".join(
        f"<div><dt>{esc(label)}</dt><dd>{esc(plan.get(key, ''))}</dd></div>"
        for key, label in (
            ("first_step", "First step"),
            ("follow_up", "Follow up"),
            ("success", "Success signal"),
        )
    )
    rejected_section = (
        '<section class="block"><p class="eyebrow">Near misses</p>'
        f'<h2 class="section">Considered, not qualified</h2><ul class="limits">{rejected_html}</ul></section>'
        if rejected_html
        else ""
    )
    scope = data.get("search_scope") or "not specified"

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>{esc(data.get('title', 'First Customer Finder'))}</title>
<style>{REPORT_CSS}</style>
</head>
<body>
<a class="skip" href="#main">Skip to report</a>
<main class="sheet" id="main">
  <header>
    <p class="meta">{meta}</p>
    <h1>{esc(data.get('title', 'First Customer Finder'))}</h1>
    <p class="verdict">{esc(data.get('verdict', 'No verdict supplied.'))}</p>
  </header>
  <dl class="facts">
    <div><dt>Product</dt><dd><a href="{product_url}" target="_blank" rel="noreferrer">{esc(data.get('product', 'Not specified'))}</a></dd></div>
    <div><dt>Target customer</dt><dd>{esc(data.get('target_customer', 'Not specified'))}</dd></div>
    <div><dt>Qualified prospects</dt><dd class="num">{len(prospects)} <span class="sub">({high_intent} high intent)</span></dd></div>
    <div><dt>Average fit score</dt><dd class="num">{average} of 100</dd></div>
  </dl>
{top_html}
  <section class="block">
    <p class="eyebrow">Shortlist</p>
    <h2 class="section">Who to talk to first</h2>
    <p class="note">Sources: {esc(scope)}.</p>
    {toolbar_html if prospects else ''}
    <div class="prospects" id="prospectsList">{prospect_html or '<p class="empty">No qualified prospects supplied.</p>'}</div>
    <p id="noResults" class="empty" style="display:none">No prospects match these filters.</p>
  </section>
  <section class="block">
    <p class="eyebrow">Patterns</p>
    <h2 class="section">Signals that repeat</h2>
    <p class="note">Problems that came up more than once. Lead with these.</p>
    <div class="patterns">{pattern_html or '<p class="empty">No repeated patterns supplied.</p>'}</div>
  </section>
  {rejected_section}
  <section class="block">
    <p class="eyebrow">Next seven days</p>
    <h2 class="section">What to do this week</h2>
    <p class="angle">{esc(plan.get('angle', 'Validate the pain before pitching the product.'))}</p>
    <dl class="steps">{plan_html}</dl>
  </section>
  <section class="block">
    <p class="eyebrow">Limits</p>
    <h2 class="section">Read this before acting</h2>
    <ul class="limits">{limits or '<li>These are potential customers inferred from public signals, not confirmed buyers.</li>'}</ul>
  </section>
  <footer>Built from public posts only. Nothing here gets sent for you.</footer>
</main>
<script>{TOOLBAR_SCRIPT}</script>
</body>
</html>"""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="Path to report JSON")
    parser.add_argument("output", type=Path, help="Path to output HTML")
    parser.add_argument("--csv", type=Path, help="Also write a spreadsheet-safe CSV of the shortlist")
    args = parser.parse_args()

    with args.input.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise SystemExit("Input JSON must contain an object at the top level.")

    for warning in collect_warnings(data):
        print(f"warning: {warning}", file=sys.stderr)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(build_html(data), encoding="utf-8")
    print(f"Created report: {args.output.resolve()}")
    if args.csv:
        args.csv.parent.mkdir(parents=True, exist_ok=True)
        # BOM so Excel opens Cyrillic and other non-ASCII text correctly. open() rather than
        # Path.write_text(newline=...), which needs Python 3.10 and macOS ships 3.9.
        with args.csv.open("w", encoding="utf-8-sig", newline="") as handle:
            handle.write(build_csv(data))
        print(f"Created CSV: {args.csv.resolve()}")


if __name__ == "__main__":
    main()
