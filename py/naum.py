from pathlib import Path

folder = Path("/home/martin/IdeaProjects/CreateForeverWrapped/py/sources/discord")
old_str = "Randomness_png"
new_str = "AbsoluteTrainiac"

for csv_path in folder.glob("*.csv"):
    text = csv_path.read_text(encoding="utf-8")
    if old_str in text:
        csv_path.write_text(text.replace(old_str, new_str), encoding="utf-8")
        print(f"Updated: {csv_path.name}")