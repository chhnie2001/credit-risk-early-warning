"""Render the educational monitoring report as a standalone issuer history."""
from collections import defaultdict
from html import escape


def render_history(report: dict) -> str:
    """Build a self-contained HTML report; all CSV-derived text is escaped."""
    issuers = defaultdict(list)
    for row in report["results"]:
        issuers[row["issuer_id"]].append(row)

    options = ['<option value="">All issuers</option>']
    sections = []
    statuses = {"review": "Review", "incomplete": "Incomplete", "no_warning": "No warning"}
    labels = {"debt_to_ebitda": "Debt / EBITDA", "interest_coverage": "Interest coverage"}
    warnings = {"leverage_increased": "Leverage increased", "coverage_declined": "Coverage declined"}

    def show(value: object) -> str:
        """Display an absent metric without implying a zero."""
        return "N/A" if value is None else escape(str(value), quote=True)

    for number, (issuer, rows) in enumerate(issuers.items(), 1):
        options.append(f'<option value="{number}">{show(issuer)}</option>')
        quarters = []
        for row in reversed(rows):
            drivers = []
            for metric, values in row["drivers"].items():
                cells = "".join(f"<td>{show(values[field])}</td>"
                                for field in ("current", "previous", "change", "warning_threshold"))
                drivers.append(f'<tr><th scope="row">{labels[metric]}</th>{cells}</tr>')
            alerts = ", ".join(warnings[item] for item in row["warnings"]) or "None triggered"
            missing = ", ".join(labels[item] for item in row["unavailable_comparisons"]) or "None"
            quarters.append(
                f'<article><h3>{show(row["period"])} · {statuses[row["status"]]}</h3>'
                f'<p>Compared with: {show(row["comparison_period"])}. '
                f'Warning score: {show(row["warning_score"])} (out of 2).</p>'
                f'<p>Warnings: {alerts}. Unavailable comparisons: {missing}.</p>'
                '<div class="scroll"><table><thead><tr><th>Ratio</th><th>Current</th>'
                '<th>Previous</th><th>Change</th><th>Trigger bound</th></tr></thead>'
                f'<tbody>{"".join(drivers)}</tbody></table></div></article>'
            )
        sections.append(
            f'<section data-issuer="{number}"><h2>{show(issuer)}</h2>'
            f'{"".join(quarters)}</section>'
        )

    return (
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<title>Issuer credit monitoring history</title>'
        '<style>body{font:1rem system-ui,sans-serif;color:#172436;background:#f5f7fb;'
        'max-width:58rem;margin:2rem auto;padding:0 1rem}'
        'article{background:#fff;border:1px solid #cad6e7;border-radius:.6rem;'
        'padding:1rem;margin:1rem 0}h3{margin-top:0}select{font:inherit;padding:.35rem}'
        '.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%;text-align:left}'
        'th,td{padding:.45rem;border-bottom:1px solid #cad6e7;white-space:nowrap}</style>'
        '<main><h1>Issuer credit monitoring history</h1>'
        '<p>Educational demonstration, not a credit opinion or default prediction. '
        'The bundled sample is synthetic. Compare only adjacent quarters; the two equally '
        'weighted rules flag a leverage increase of at least 0.5x or a coverage decrease '
        'of at least 0.5x. A score is unavailable if either comparison is missing.</p>'
        f'<p>Read {show(report["observations_read"])} rows; selected '
        f'{show(report["observations_selected"])}; reported {show(report["observations_reported"])}.</p>'
        '<label for="issuer">Show issuer: </label>'
        f'<select id="issuer" disabled>{"".join(options)}</select>'
        '<noscript><p>JavaScript is off; all issuer sections are displayed below.</p></noscript>'
        f'{"".join(sections)}</main>'
        '<script>const select = document.getElementById("issuer");'
        'select.disabled = false;'
        'select.addEventListener("change", () => {'
        'for (const section of document.querySelectorAll("[data-issuer]")) {'
        'section.hidden = select.value !== "" && section.dataset.issuer !== select.value;'
        '}});</script></html>'
    )
