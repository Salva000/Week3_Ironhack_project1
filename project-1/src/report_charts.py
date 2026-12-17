"""Generate deterministic class dashboard charts for the Notion report."""

from pathlib import Path


SKILL_FILENAME = "class_skill_mastery.png"
SCORE_FILENAME = "class_score_distribution.png"
HEATMAP_FILENAME = "student_skill_heatmap.png"

SKILL_CAPTION = "Class skill mastery (%)"
SCORE_CAPTION = "Class score distribution (students)"
HEATMAP_CAPTION = "Student skill mastery heatmap (%)"


# Import matplotlib lazily so a chart problem never stops the report workflow.
def _pyplot():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    return plt


# Keep chart styling consistent across all report images.
def _style_axes(ax, title, xlabel=None, ylabel=None):
    ax.set_title(title, fontsize=14, fontweight="bold", loc="left", pad=12)
    if xlabel:
        ax.set_xlabel(xlabel, fontsize=10)
    if ylabel:
        ax.set_ylabel(ylabel, fontsize=10)
    ax.tick_params(axis="both", labelsize=9)
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)
    ax.grid(True, axis="x", alpha=0.25, linestyle="--")
    ax.set_axisbelow(True)


# Draw a horizontal bar chart of class mastery by skill.
def _skill_mastery_chart(plt, report, path):
    percentages = report.get("class_summary", {}).get("skill_percentages", {})
    items = sorted((skill.replace("_", " ").title(), value)
                   for skill, value in percentages.items())
    fig, ax = plt.subplots(figsize=(9, max(2.8, 0.55 * len(items) + 1.5)))
    if not items:
        ax.text(0.5, 0.5, "No skill data available", ha="center", va="center",
                transform=ax.transAxes, fontsize=12, color="#6b7280")
        ax.set_axis_off()
    else:
        labels = [label for label, _ in items]
        values = [value if isinstance(value, (int, float)) else 0 for _, value in items]
        colors = ["#2563eb" if value is not None else "#cbd5e1"
                  for _, value in items]
        bars = ax.barh(labels, values, color=colors, height=0.58)
        ax.set_xlim(0, 100)
        for bar, (_, value) in zip(bars, items):
            label = f"{value:g}%" if value is not None else "Unavailable"
            ax.text(min(bar.get_width() + 1.5, 96), bar.get_y() + bar.get_height() / 2,
                    label, va="center", fontsize=9, color="#111827")
        _style_axes(ax, SKILL_CAPTION, xlabel="Mastery (%)")
    fig.tight_layout()
    fig.savefig(path, dpi=140, bbox_inches="tight", facecolor="white")
    plt.close(fig)


# Draw a score-band distribution chart for the class.
def _score_distribution_chart(plt, report, path):
    scores = report.get("class_summary", {}).get("student_scores", [])
    percentages = []
    for item in scores:
        score, maximum = item.get("score"), item.get("max_score")
        if isinstance(score, (int, float)) and isinstance(maximum, (int, float)) and maximum:
            percentages.append(100 * score / maximum)
    bands = [("Below 60%", 0, 60), ("60-69%", 60, 70), ("70-79%", 70, 80),
             ("80-89%", 80, 90), ("90-100%", 90, 100.01)]
    labels = []
    counts = []
    for label, low, high in bands:
        labels.append(label)
        counts.append(sum(1 for value in percentages if low <= value < high))
    fig, ax = plt.subplots(figsize=(9, 3.2))
    if not percentages:
        ax.text(0.5, 0.5, "No numeric scores available", ha="center", va="center",
                transform=ax.transAxes, fontsize=12, color="#6b7280")
        ax.set_axis_off()
    else:
        bars = ax.bar(labels, counts, color="#0f766e", width=0.62)
        for bar, count in zip(bars, counts):
            ax.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + 0.05,
                    str(count), ha="center", va="bottom", fontsize=9)
        _style_axes(ax, SCORE_CAPTION, xlabel="Score band", ylabel="Students")
        ax.set_ylim(0, max(counts + [1]) + 1)
        ax.grid(False)
    fig.tight_layout()
    fig.savefig(path, dpi=140, bbox_inches="tight", facecolor="white")
    plt.close(fig)


# Draw one heatmap showing every student's mastery across class skills.
def _student_skill_heatmap(plt, report, facts, path):
    import numpy as np

    student_skills = facts.get("student_skills") or {}
    student_ids = [student["student_id"] for student in report.get("students", [])]
    skills = sorted({skill for values in student_skills.values() for skill in values})
    if not skills:
        skills = sorted(report.get("class_summary", {}).get("skill_percentages", {}))
    fig, ax = plt.subplots(figsize=(max(7, 1.35 * len(skills) + 2),
                                     max(3, 0.34 * max(1, len(student_ids)) + 1.6)))
    if not student_ids or not skills:
        ax.text(0.5, 0.5, "No student skill data available", ha="center", va="center",
                transform=ax.transAxes, fontsize=12, color="#6b7280")
        ax.set_axis_off()
    else:
        matrix = np.full((len(student_ids), len(skills)), np.nan)
        for row, student_id in enumerate(student_ids):
            values = student_skills.get(student_id, {})
            for column, skill in enumerate(skills):
                value = values.get(skill)
                if isinstance(value, (int, float)):
                    matrix[row, column] = value
        cmap = plt.get_cmap("RdYlGn").with_extremes(bad="#e5e7eb")
        image = ax.imshow(np.ma.masked_invalid(matrix), cmap=cmap, vmin=0, vmax=100,
                          aspect="auto")
        ax.set_xticks(range(len(skills)),
                      [skill.replace("_", " ").title() for skill in skills],
                      rotation=25, ha="right", fontsize=9)
        ax.set_yticks(range(len(student_ids)), student_ids, fontsize=9)
        for row in range(len(student_ids)):
            for column in range(len(skills)):
                value = matrix[row, column]
                label = "Unavailable" if np.isnan(value) else f"{value:g}%"
                ax.text(column, row, label, ha="center", va="center", fontsize=8,
                        color="#111827" if not np.isnan(value) and value >= 35 else "#374151")
        colorbar = fig.colorbar(image, ax=ax, fraction=0.035, pad=0.02)
        colorbar.set_label("Mastery (%)")
        _style_axes(ax, HEATMAP_CAPTION)
        ax.grid(False)
    fig.tight_layout()
    fig.savefig(path, dpi=140, bbox_inches="tight", facecolor="white")
    plt.close(fig)


# Build all dashboard chart files and return their paths and captions.
def build_charts(report, facts, folder):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    plt = _pyplot()
    charts = [
        {"path": folder / SKILL_FILENAME, "filename": SKILL_FILENAME,
         "caption": SKILL_CAPTION},
        {"path": folder / SCORE_FILENAME, "filename": SCORE_FILENAME,
         "caption": SCORE_CAPTION},
        {"path": folder / HEATMAP_FILENAME, "filename": HEATMAP_FILENAME,
         "caption": HEATMAP_CAPTION},
    ]
    _skill_mastery_chart(plt, report, charts[0]["path"])
    _score_distribution_chart(plt, report, charts[1]["path"])
    _student_skill_heatmap(plt, report, facts, charts[2]["path"])
    return charts
