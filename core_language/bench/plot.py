import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402


def plot_all(summary, out_dir):
    for label, res in summary["results"].items():
        if not res:
            continue
        items = sorted(((k, v["mean"]) for k, v in res.items()), key=lambda x: x[1])
        names = [x[0] for x in items]
        means = [x[1] for x in items]
        plt.figure(figsize=(12, 6))
        bars = plt.bar(names, means, color="steelblue")
        plt.yscale("log")
        plt.ylabel("Mean wall-clock time (s, log scale)")
        plt.xlabel("Language")
        plt.title(f"Task: {label}  (lower is better)")
        for b, mval in zip(bars, means):
            plt.text(
                b.get_x() + b.get_width() / 2,
                b.get_height(),
                f"{mval:.4g}s",
                ha="center",
                va="bottom",
                fontsize=8,
            )
        plt.tight_layout()
        plt.savefig(f"{out_dir}/{label}.png", dpi=120)
        plt.close()
