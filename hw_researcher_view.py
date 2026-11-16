"""The researcher payload: the evidence, in one place, with its defects.

Sections, in the order a reader needs them:

    dataset      what the numbers come from, what was dropped, what is wrong
                 with the file, and whether any target is derived from a feature
    task         the question, the split, the baselines, the score
    controls     label shuffle, learning curve, duplicate audit, train vs held-out
    gate         the vocabulary the farmer card is built from
    quality log  every reading this node sent, with the reason for each refusal
    calibration  every calibration event recorded for the node
    bundle       the hashes, so a reader can check nothing moved
    earlier study  the laboratory work, labelled as laboratory work

It is HTML and JSON from the same dict.  No script runs on the page.
"""
from __future__ import annotations

import json

import hw_gate
import hw_schema


def build(bundle: dict, store: dict, quality_log: list[dict],
          calibration_log: list[dict], legacy: dict | None,
          registry: dict | None = None, node: str = "") -> dict:
    results = bundle["results"]
    verdict = results.get("verdict", {})
    controls = results.get("controls", {})
    return {
        "schema_version": 1,
        "view": "hw_researcher",
        "role": "researcher",
        "node": node,
        "dataset": results.get("dataset", {}),
        "registry": registry or {},
        "schema": hw_schema.describe(),
        "task": {
            "protocol": results.get("protocol", {}),
            "verdict": verdict,
            "summary": results.get("summary", []),
            "interval": results.get("interval", {}),
            "bands": results.get("bands", {}),
            "reading_bands": results.get("reading_bands", {}),
        },
        "controls": controls,
        "gate": hw_gate.describe(),
        "store": store,
        "quality_log": quality_log,
        "calibration_log": calibration_log,
        "bundle": {
            "model_version": bundle["meta"].get("model_version"),
            "results_sha256": bundle["meta"].get("results_sha256"),
            "model_sha256": bundle["meta"].get("model_sha256"),
            "environment": bundle["meta"].get("environment"),
            "trained_at": bundle["meta"].get("trained_at"),
            "features": bundle["features"],
        },
        "earlier_study": legacy,
    }


_CSS = """
:root{--ink:#18271D;--muted:#566259;--line:#DDE6DB;--g:#26734D;box-sizing:border-box}
*,*::before,*::after{box-sizing:inherit}
body{margin:0;font:15px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace;
color:var(--ink);background:#F4F7F2;padding:20px}
main{max-width:1100px;margin:0 auto}
h1{font-size:22px;font-family:system-ui,sans-serif}
h2{font-family:system-ui,sans-serif;font-size:15px;text-transform:uppercase;
letter-spacing:.07em;color:var(--g);margin:26px 0 8px}
section{background:#fff;border:1.5px solid var(--line);border-radius:14px;
padding:14px 16px;overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:13px}
th,td{text-align:left;padding:5px 8px;border-bottom:1px solid var(--line);
vertical-align:top}
th{color:var(--muted);font-weight:600}
.flag{background:#FFF1DC;border-radius:6px;padding:1px 6px;margin-right:4px;
display:inline-block}
.ok{color:var(--g);font-weight:700}
.no{background:#FBE4E0;border-radius:6px;padding:1px 6px;display:inline-block}
pre{white-space:pre-wrap;margin:0;font-size:12.5px}
.note{color:var(--muted);font-family:system-ui,sans-serif;font-size:13px}
"""


def _esc(text) -> str:
    s = "" if text is None else str(text)
    return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def _table(rows: list[dict], columns: list[str],
           empty: str = "nothing recorded") -> str:
    if not rows:
        return f"<p class='note'>{_esc(empty)}</p>"
    head = "".join(f"<th>{_esc(c)}</th>" for c in columns)
    body = "".join(
        "<tr>" + "".join(f"<td>{_esc(r.get(c))}</td>" for c in columns) + "</tr>"
        for r in rows)
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def render(payload: dict) -> str:
    ds = payload["dataset"]
    v = payload["task"]["verdict"]
    files = "".join(
        f"<li>{_esc(f.get('file'))} - {_esc(f.get('bytes'))} bytes - "
        f"sha256 {_esc(f.get('sha256'))}</li>" for f in ds.get("files", []))
    dropped = "".join(f"<li><b>{_esc(k)}</b>: {_esc(v_)}</li>"
                      for k, v_ in ds.get("columns_dropped", {}).items())
    defects = "".join(f"<li>{_esc(d)}</li>" for d in ds.get("defects", []))
    groups = ds.get("groups", {})
    time = ds.get("time", {})
    leak = ds.get("leakage", {})
    controls = payload["controls"]
    shuffle = controls.get("label_shuffle", {})
    leaked = controls.get("leaked_test_rows")
    cal_rows = payload["calibration_log"]
    q_rows = payload["quality_log"]
    node = payload.get("node") or ""
    legacy = payload.get("earlier_study")
    legacy_block = (
        f"<h2>Earlier laboratory study (not this product)</h2><section>"
        f"<p class='note'>{_esc(legacy.get('label'))}</p>"
        f"<pre>{_esc(json.dumps(legacy, indent=2)[:4000])}</pre></section>"
        if legacy else "")

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="pima-view" content="hw_researcher">
<title>Pima: evidence</title><style>{_CSS}</style></head>
<body><main>
<h1>Hardware study: evidence</h1>
<p class="note">Department of Computing and Technology. Every number below is
copied from a file in this repository, named beside it.</p>
<p class="note">Node <b>{_esc(node)}</b>, chosen because it was the last to send;
add <code>?node=</code> to the address to read another. The card at
<a href="/hw">/hw</a> is the farmer surface. The soil carbon numbers, their
interval and the noise sweep are on the <a href="/dashboard">dashboard</a>.</p>

<h2>Task and result</h2><section>
<table><tbody>
<tr><th>task</th><td>{_esc(payload['task']['protocol'].get('task'))}</td></tr>
<tr><th>features from the node</th><td>{_esc(', '.join(payload['task']['protocol'].get('features', [])))}</td></tr>
<tr><th>target</th><td>{_esc(payload['task']['protocol'].get('target'))}</td></tr>
<tr><th>groups</th><td>{_esc(payload['task']['protocol'].get('groups'))}</td></tr>
<tr><th>beats baseline</th><td><span class="{'ok' if v.get('beats_baseline') else 'no'}">{_esc(v.get('beats_baseline'))}</span></td></tr>
<tr><th>best model</th><td>{_esc(v.get('best_model'))} </td></tr>
<tr><th>R2 (mean over folds)</th><td>{_esc(v.get('best_r2'))}</td></tr>
<tr><th>RMSE best / baseline</th><td>{_esc(v.get('best_rmse'))} / {_esc(v.get('floor_rmse'))} ({_esc(v.get('floor_baseline'))})</td></tr>
<tr><th>folds won</th><td>{_esc(v.get('fold_wins'))} of {_esc(v.get('folds'))}</td></tr>
<tr><th>conclusion</th><td>{_esc(v.get('statement'))}</td></tr>
</tbody></table></section>

<h2>Folds (mean and standard deviation across grouped folds)</h2><section>
{_table(payload['task']['summary'], ['split', 'model', 'folds', 'r2_mean', 'r2_sd', 'rmse_mean', 'rmse_sd', 'coverage80_mean', 'halfwidth80_mean', 'train_rmse_mean', 'leaked_rows'])}
</section>

<h2>Controls</h2><section>
<table><tbody>
<tr><th>label shuffle</th><td>{_esc(shuffle.get('runs'))} runs, R2 {_esc(shuffle.get('r2_mean'))} +/- {_esc(shuffle.get('r2_sd'))}</td></tr>
<tr><th>test rows also in train</th><td>{_esc(leaked)}</td></tr>
<tr><th>interval</th><td>{_esc(payload['task']['interval'].get('method'))}; 80% half-width {_esc(payload['task']['interval'].get('halfwidth_80_mean'))}, coverage {_esc(payload['task']['interval'].get('coverage_80_mean'))}</td></tr>
</tbody></table>
{_table(controls.get('learning_curve', []), ['groups_used', 'n_train', 'train_rmse', 'test_rmse', 'test_r2'])}
</section>

<h2>Dataset</h2><section>
<table><tbody>
<tr><th>title</th><td>{_esc(ds.get('title'))}</td></tr>
<tr><th>DOI</th><td>{_esc(ds.get('doi'))}</td></tr>
<tr><th>licence</th><td>{_esc(ds.get('licence'))}</td></tr>
<tr><th>site</th><td>{_esc(ds.get('site'))}</td></tr>
<tr><th>rows read</th><td>{_esc(ds.get('rows_read'))}</td></tr>
<tr><th>groups</th><td>{_esc(groups.get('series'))} series over {_esc(groups.get('plot_slots'))} plot slots; key {_esc(groups.get('group_key'))}</td></tr>
<tr><th>time span</th><td>{_esc(time.get('first_reading'))} to {_esc(time.get('last_reading'))}; weeks {_esc(time.get('weeks'))}</td></tr>
<tr><th>complete series</th><td>{_esc(time.get('complete_series'))}</td></tr>
<tr><th>target derived from a feature</th><td>{_esc(leak.get('target_is_same_column_as_a_feature'))}</td></tr>
<tr><th>leakage note</th><td>{_esc(leak.get('note'))}</td></tr>
</tbody></table>
<p class="note">Files:</p><ul class="note">{files}</ul>
<p class="note">Columns dropped, and why:</p><ul class="note">{dropped}</ul>
<p class="note">Defects recorded:</p><ul class="note">{defects}</ul>
</section>

<h2>Reading quality log</h2><section>
{_table(q_rows, ['ts', 'outcome', 'flags', 'ph', 'ec_dsm', 'moisture_pct', 'temp_c'],
        f'this node ({node}) has sent nothing yet')}
</section>

<h2>Node calibration log</h2><section>
{_table(cal_rows, ['recorded_on', 'method', 'offsets', 'note'],
        f'no calibration recorded for {node}; its readings are refused until one is')}
</section>

<h2>Gate</h2><section><pre>{_esc(json.dumps(payload['gate'], indent=2))}</pre></section>

<h2>Bundle</h2><section><pre>{_esc(json.dumps(payload['bundle'], indent=2))}</pre></section>

{legacy_block}
</main></body></html>"""
