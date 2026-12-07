"""
Сверка иконок: аудит покрытия игры артом и детектор дефицита.

Логика проверки повторяет правила Godot (icon_registry.gd:item_icon_path):
  1. Свой личный файл (<slug>.webp) -> 🟢 Полностью готов и в игре.
  2. Личный файл в output/_catalog/ -> 🟡 Нарезан в Png4Game, ждёт копирования в игру.
  3. Закрыто общей иконкой категории -> ℹ️ Чертежи recipe.webp (в игре уже есть свиток, арт не нужен).
  4. Dev-предметы (cheat_*) -> 🛠 Игроку не видны, арт не требуется.
  5. Ни своего файла, ни категории -> 🔴 РЕАЛЬНЫЙ ДЕФИЦИТ АРТА (в игре текстовые эмодзи).

Результаты выводятся в терминал и перезаписывают User_files/Дефицит_иконок.txt.
"""
import os
import sys
import re
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SETTINGS_FILE = ROOT / "settings.json"
DEFAULT_GAME_DIR = Path.home() / "Documents" / "Game"  # без имени пользователя в коде (репо публичный)
OUTPUT_REPORT = ROOT / "User_files" / "Дефицит_иконок.txt"
CATALOG_DIR = ROOT / "output" / "_catalog"

for stream in (sys.stdout, sys.stderr):
    if hasattr(stream, "reconfigure"):
        stream.reconfigure(encoding="utf-8")


def get_game_dir():
    if SETTINGS_FILE.exists():
        try:
            data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            if "project_game_dir" in data:
                return Path(data["project_game_dir"])
        except Exception:
            pass
    return DEFAULT_GAME_DIR


def parse_icon_registry(ir_path):
    """Парсит scripts/icon_registry.gd -> {key: {slug, path, label, emoji}}."""
    if not ir_path.exists():
        return {}
    text = ir_path.read_text(encoding="utf-8")
    entries = {}
    pattern = re.compile(r'["\']([a-zA-Z0-9_]+)["\']\s*:\s*\{([^}]+)\}')
    for m in pattern.finditer(text):
        key = m.group(1)
        body = m.group(2)
        path_m = re.search(r'["\']path["\']\s*:\s*["\']([^"\']*)["\']', body)
        label_m = re.search(r'["\']label["\']\s*:\s*["\']([^"\']*)["\']', body)
        emoji_m = re.search(r'["\']emoji["\']\s*:\s*["\']([^"\']*)["\']', body)

        path_val = path_m.group(1) if path_m else ""
        label_val = label_m.group(1) if label_m else key
        emoji_val = emoji_m.group(1) if emoji_m else ""

        if path_val.startswith("res://assets/icons/"):
            slug = path_val[len("res://assets/icons/"):]
        elif path_val:
            slug = Path(path_val).stem
        else:
            slug = key

        entries[key] = {
            "slug": slug,
            "path": path_val,
            "label": label_val,
            "emoji": emoji_val,
        }
    return entries


def parse_item_registry(it_path):
    """Парсит scripts/item_registry.gd -> {slug: {category, label}}."""
    if not it_path.exists():
        return {}
    text = it_path.read_text(encoding="utf-8")
    items = {}
    pattern = re.compile(
        r'_register\(\s*["\']([a-zA-Z0-9_]+)["\']\s*,\s*["\']([a-zA-Z0-9_]+)["\']\s*,\s*\{([^}]+)\}',
        re.DOTALL
    )
    for m in pattern.finditer(text):
        slug = m.group(1)
        cat = m.group(2)
        body = m.group(3)
        name_m = re.search(r'["\']display_name["\']\s*:\s*["\']([^"\']*)["\']', body)
        label_val = name_m.group(1) if name_m else slug
        items[slug] = {
            "category": cat,
            "label": label_val,
        }
    return items


def scan_webp_files(folder):
    """Сканирует папку -> {slug_lower: (exact_filename, path)}."""
    if not folder.exists():
        return {}
    res = {}
    for p in folder.glob("*.webp"):
        res[p.stem.lower()] = (p.stem, p)
    return res


def main():
    game_dir = get_game_dir()
    ir_path = game_dir / "scripts" / "icon_registry.gd"
    it_path = game_dir / "scripts" / "item_registry.gd"
    assets_dir = game_dir / "assets" / "icons"

    print("=" * 64)
    print("         СВЕРКА ИКОНОК: АУДИТ ПОКРЫТИЯ И ДЕФИЦИТ")
    print("=" * 64)
    print(f"Целевой проект игры: {game_dir}")
    if not game_dir.exists():
        print(f"\n❌ Ошибка: Папка игры не найдена: {game_dir}")
        print("Проверь путь 'project_game_dir' в settings.json.")
        return

    icon_reg = parse_icon_registry(ir_path)
    item_reg = parse_item_registry(it_path)
    game_files = scan_webp_files(assets_dir)
    catalog_files = scan_webp_files(CATALOG_DIR)

    # 1. Мастер-требования игры
    reqs = {}
    for slug, it in item_reg.items():
        reqs[slug] = {
            "label": it["label"],
            "raw_category": it["category"],
            "category": f"item: {it['category']}",
            "source": "item_registry",
        }
    for key, ic in icon_reg.items():
        slug = ic["slug"]
        if slug not in reqs:
            reqs[slug] = {
                "label": ic["label"],
                "raw_category": "ui",
                "category": "ui / status",
                "source": "icon_registry",
            }

    total_reqs = len(reqs)

    # 2. Аудит по 3-ступенчатой логике игры
    in_game_own = {}          # 🟢 Свой личный файл в игре
    in_catalog_only = {}      # 🟡 Нарезано в Png4Game, ждёт копирования
    category_fallback = {}    # ℹ️ Чертежи, использующие recipe.webp (уже работают!)
    dev_cheats = {}           # 🛠 Dev-предметы (арт не требуется)
    real_missing = {}         # 🔴 РЕАЛЬНЫЙ ДЕФИЦИТ (где в игре сейчас эмодзи)
    case_warnings = []

    for slug, meta in reqs.items():
        slug_low = slug.lower()
        raw_cat = meta.get("raw_category", "")

        # 1. Свой файл в игре
        if slug_low in game_files:
            exact_stem, _ = game_files[slug_low]
            if exact_stem != slug:
                case_warnings.append(
                    f"Коллизия регистра в игре: на диске '{exact_stem}.webp', в коде '{slug}'"
                )
            in_game_own[slug] = meta

        # 2. Свой файл в локальном каталоге мастерской
        elif slug_low in catalog_files:
            exact_stem, _ = catalog_files[slug_low]
            if exact_stem != slug:
                case_warnings.append(
                    f"Коллизия регистра в каталоге: в _catalog '{exact_stem}.webp', в коде '{slug}'"
                )
            in_catalog_only[slug] = meta

        # 3. Dev-предметы без арта
        elif raw_cat == "cheat" or slug.startswith("cheat_"):
            dev_cheats[slug] = meta

        # 4. Фолбэк на общую иконку категории (например, recipe.webp для всех рецептов)
        elif raw_cat in game_files:
            category_fallback[slug] = (meta, raw_cat)

        # 5. Реальный дефицит (картинки нет вообще, игра показывает текстовые эмодзи)
        else:
            real_missing[slug] = meta

    # Поиск сирот (файлов на диске игры, которых нет в требованиях)
    reqs_lower = {s.lower() for s in reqs}
    orphans = [exact for low, (exact, _) in game_files.items() if low not in reqs_lower]

    # Считаем покрытие игры визуальным артом:
    # Игроку видны иконки у: in_game_own (155) + category_fallback (34) = 189 предметов
    total_playable = total_reqs - len(dev_cheats)
    visual_covered = len(in_game_own) + len(category_fallback)
    pct_covered = (visual_covered / total_playable * 100) if total_playable else 0

    print(f"\nВсего сущностей в игре: {total_reqs} (из них игровых: {total_playable})")
    print(f"  🟢 Имеют свой личный арт:          {len(in_game_own):>3}")
    print(f"  ℹ️  Закрыты общей иконкой категории: {len(category_fallback):>3} (рецепты -> recipe.webp)")
    print(f"  🛠  Dev-предметы (без арта):        {len(dev_cheats):>3}")
    print(f"  -------------------------------------------")
    print(f"  📊 Фактическое покрытие игры артом: {visual_covered} / {total_playable} ({pct_covered:.1f}%)")
    print(f"  🔴 РЕАЛЬНЫЙ ДЕФИЦИТ (нужно рисовать): {len(real_missing):>2} иконок")

    # 3. Формирование текстового отчёта
    lines = []
    lines.append("=" * 64)
    lines.append("         АКТУАЛЬНЫЙ ДЕФИЦИТ ИКОНОК ДЛЯ ИГРЫ (Game)")
    lines.append("=" * 64)
    lines.append(f"Покрытие игры графикой: {visual_covered} / {total_playable} ({pct_covered:.1f}%)")
    lines.append(f"  • Свой уникальный арт: {len(in_game_own)} шт.")
    lines.append(f"  • Общий арт категории (recipe.webp): {len(category_fallback)} шт.")
    lines.append(f"  • Dev-читы (без арта): {len(dev_cheats)} шт.")
    lines.append(f"  • РЕАЛЬНЫЙ ДЕФИЦИТ (где в игре эмодзи): {len(real_missing)} шт.\n")

    if in_catalog_only:
        lines.append("-" * 64)
        lines.append(f"🟡 НАРЕЗАНО В PNG4GAME (ЖДЁТ КОПИРОВАНИЯ В ИГРУ: {len(in_catalog_only)} шт.):")
        for s in sorted(in_catalog_only):
            m = in_catalog_only[s]
            lines.append(f"  - {s:<24} | {m['label']} [{m['category']}]")
        lines.append("")

    lines.append("-" * 64)
    lines.append(f"🔴 РЕАЛЬНЫЙ ДЕФИЦИТ АРТА (ГДЕ В ИГРЕ СЕЙЧАС ЭМОДЗИ: {len(real_missing)} шт.):")
    lines.append("  (Вот эти иконки нужно нарисовать в Nano Banana и нарезать):")
    by_cat = {}
    for s, m in real_missing.items():
        by_cat.setdefault(m["category"], []).append((s, m["label"]))

    for cat in sorted(by_cat):
        items = by_cat[cat]
        lines.append(f"\n  [{cat.upper()}] ({len(items)} шт.):")
        for s, l in sorted(items):
            lines.append(f"    - {s:<22} | {l}")

    lines.append("\n" + "-" * 64)
    lines.append(f"ℹ️ ЗАКРЫТО ОБЩЕЙ ИКОНКОЙ КАТЕГОРИИ (РЕЦЕПТЫ: {len(category_fallback)} шт.):")
    lines.append("  (Все чертежи уже показывают recipe.webp — отдельный арт НЕ требуется):")
    for s in sorted(category_fallback):
        m, cat_icon = category_fallback[s]
        lines.append(f"    - {s:<26} | {m['label']} [показывает {cat_icon}.webp]")

    if dev_cheats:
        lines.append("\n" + "-" * 64)
        lines.append(f"🛠 DEV-ПРЕДМЕТЫ (БЕЗ АРТА: {len(dev_cheats)} шт.):")
        for s in sorted(dev_cheats):
            m = dev_cheats[s]
            lines.append(f"    - {s:<26} | {m['label']}")

    if case_warnings or orphans:
        lines.append("\n" + "-" * 64)
        lines.append("⚠ ПРЕДУПРЕЖДЕНИЯ:")
        for w in case_warnings:
            lines.append(f"  • {w}")
        if orphans:
            lines.append(f"  • Файлы на диске игры, не найденные в реестрах ({len(orphans)}):")
            for o in sorted(orphans):
                lines.append(f"      - {o}.webp")

    lines.append("\n" + "=" * 64)

    report_text = "\n".join(lines)
    OUTPUT_REPORT.parent.mkdir(parents=True, exist_ok=True)
    # Полная перезапись файла при каждом запуске
    OUTPUT_REPORT.write_text(report_text, encoding="utf-8")

    # Печать краткого резюме в консоль
    print(f"\n🔴 Что реально осталось нарисовать ({len(real_missing)} шт.):")
    for cat in sorted(by_cat):
        items = by_cat[cat]
        print(f"   [{cat}] — {len(items)} шт.")

    if case_warnings:
        print(f"\n⚠ Предупреждения регистра: {len(case_warnings)} (см. отчёт)")

    print(f"\n✅ Файл полностью перезаписан свежими данными:")
    print(f"   {OUTPUT_REPORT.resolve()}")


if __name__ == "__main__":
    main()
