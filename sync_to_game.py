"""
Умный шлюз синхронизации и экспорта иконок в проект Game (Quality Gate).

Соблюдает строгий принцип CQS (разделение проверки и действия):
- Не дублирует парсеры реестров игры, а импортирует их из check_icons.py.
- Валидирует кандидатов по белому списку сущностей (icon_registry.gd + item_registry.gd).
- Фильтрует опечатки и мусор (Player.webp, craft.webp).
- Пропускает идентичные дубликаты (не делает лишней работы).
- Блокирует автоматическую перезапись при конфликте размеров арта (Бижа 2 vs Бижа 1).
- Всегда выполняет предварительный Dry-Run аудит перед физическим копированием.
"""
import os
import sys
import shutil
import argparse
from pathlib import Path

# Консоль Windows по умолчанию cp1251 — держим UTF-8 (architecture.md §1)
for stream in (sys.stdout, sys.stderr):
    if hasattr(stream, "reconfigure"):
        stream.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parent
CATALOG_DIR = ROOT / "output" / "_catalog"

# Импортируем готовые парсеры из check_icons.py (DRY)
try:
    from check_icons import get_game_dir, parse_icon_registry, parse_item_registry
except ImportError:
    # Запасной вариант при вызове из другого каталога
    sys.path.insert(0, str(ROOT))
    from check_icons import get_game_dir, parse_icon_registry, parse_item_registry


def get_game_whitelist(game_dir: Path) -> dict:
    """Собирает белый список всех зарегистрированных слугов игры.

    Возвращает:
      {slug_lower: {'label': str, 'source': 'icon_registry' | 'item_registry'}}
    """
    ir_path = game_dir / "scripts" / "icon_registry.gd"
    it_path = game_dir / "scripts" / "item_registry.gd"

    ir_entries = parse_icon_registry(ir_path)
    it_entries = parse_item_registry(it_path)

    whitelist = {}
    for key, data in ir_entries.items():
        slug = data["slug"].lower()
        whitelist[slug] = {
            "label": data.get("label", key),
            "source": "icon_registry",
            "orig_slug": data["slug"],
        }

    for slug_raw, data in it_entries.items():
        slug = slug_raw.lower()
        # Если предмет уже есть в icon_registry, сохраняем label предмета
        whitelist[slug] = {
            "label": data.get("label", slug_raw),
            "source": "item_registry",
            "orig_slug": slug_raw,
        }

    return whitelist


def scan_candidates(source_path: Path) -> dict:
    """Сканирует исходную папку на наличие .webp/.png иконок.

    Возвращает:
      {slug_lower: Path}
    """
    if not source_path.exists():
        return {}

    candidates = {}
    # Если передан файл, а не папка
    if source_path.is_file():
        if source_path.suffix.lower() in (".webp", ".png"):
            candidates[source_path.stem.lower()] = source_path
        return candidates

    # Сканируем папку (включая подпапки named, если передана папка листа)
    target_files = list(source_path.glob("*.webp")) + list(source_path.glob("*.png"))
    named_sub = source_path / "named"
    if named_sub.exists() and named_sub.is_dir():
        target_files.extend(list(named_sub.glob("*.webp")) + list(named_sub.glob("*.png")))

    for p in target_files:
        stem = p.stem.lower()
        # Приоритет отдаётся файлам из named/ или более поздним
        candidates[stem] = p

    return candidates


def audit_sync(candidates: dict, game_dir: Path, whitelist: dict) -> dict:
    """Сравнивает кандидатов с игрой и классифицирует на 4 группы.

    Группы:
      - identical: есть в игре, размер совпадает (100% актуален).
      - conflicts: есть в игре, но размер отличается (разный арт!).
      - unknown: нет в коде игры (мусор, опечатки, сырые имена).
      - new_valid: есть в коде игры, отсутствует в assets/icons (дефицит!).
    """
    icons_dir = game_dir / "assets" / "icons"
    game_files = {}
    if icons_dir.exists():
        for p in icons_dir.glob("*.webp"):
            game_files[p.stem.lower()] = p

    audit = {
        "identical": [],  # (slug, src_path, game_path)
        "conflicts": [],  # (slug, src_path, game_path, src_size, game_size, label)
        "unknown": [],    # (slug, src_path)
        "new_valid": [],  # (slug, src_path, label)
    }

    for slug, src_path in candidates.items():
        label = whitelist.get(slug, {}).get("label", slug)

        # 1. Проверка по белому списку игры
        if slug not in whitelist:
            audit["unknown"].append((slug, src_path))
            continue

        # 2. Проверка наличия в игре
        if slug in game_files:
            game_path = game_files[slug]
            src_size = src_path.stat().st_size
            game_size = game_path.stat().st_size

            if src_size == game_size:
                audit["identical"].append((slug, src_path, game_path))
            else:
                audit["conflicts"].append(
                    (slug, src_path, game_path, src_size, game_size, label)
                )
        else:
            audit["new_valid"].append((slug, src_path, label))

    return audit


def print_audit_report(audit: dict, source_desc: str, game_dir: Path):
    """Выводит человекочитаемый отчёт аудита в терминал."""
    print("=" * 64)
    print("        УМНЫЙ ШЛЮЗ ЭКСПОРТА И СИНХРОНИЗАЦИИ (Quality Gate)")
    print("=" * 64)
    print(f"Источник кандидатов: {source_desc}")
    print(f"Целевой проект игры: {game_dir}")
    print("-" * 64)

    print(f"1. 🟢 УЖЕ В ИГРЕ (идентичны): {len(audit['identical']):>3} шт. (пропущены)")

    if audit["conflicts"]:
        print(f"\n2. 🟡 КОНФЛИКТ ВЕРСИЙ (разный арт): {len(audit['conflicts'])} шт.")
        print("   Внимание! В игре уже есть эти иконки, но размер файла отличается:")
        for slug, src_path, _, src_size, game_size, label in audit["conflicts"]:
            diff_kb = (src_size - game_size) / 1024
            sign = "+" if diff_kb > 0 else ""
            print(f"   - {slug}.webp ({label}): новый {src_size} б vs в игре {game_size} б ({sign}{diff_kb:.1f} KB)")
    else:
        print(f"2. 🟡 КОНФЛИКТ ВЕРСИЙ:          0 шт.")

    if audit["unknown"]:
        print(f"\n3. 🔴 НЕИЗВЕСТНЫЕ / МУСОР / ОПЕЧАТКИ: {len(audit['unknown'])} шт.")
        print("   Внимание! Этих слугов нет в item_registry.gd и icon_registry.gd:")
        for slug, src_path in audit["unknown"]:
            print(f"   - {src_path.name} (путь: {src_path}) -> нет пути в коде игры!")
        print("   💡 Переименуйте файлы в соответствии со слугами игры перед экспортом.")
    else:
        print(f"3. 🔴 НЕИЗВЕСТНЫЕ / ОПЕЧАТКИ:   0 шт.")

    if audit["new_valid"]:
        print(f"\n4. ✨ ГОТОВЫ К ДОБАВЛЕНИЮ В ИГРУ (новый арт): {len(audit['new_valid'])} шт.")
        for slug, src_path, label in audit["new_valid"]:
            print(f"   + {slug}.webp | {label}")
    else:
        print(f"4. ✨ НОВЫЕ ДЛЯ ИГРЫ:           0 шт.")

    print("=" * 64)


def execute_sync(
    audit: dict,
    game_dir: Path,
    copy_to_catalog: bool = True,
    overwrite_conflicts: bool = False,
) -> int:
    """Копирует проверенные новые иконки в Game/assets/icons/ и output/_catalog/."""
    icons_dir = game_dir / "assets" / "icons"
    icons_dir.mkdir(parents=True, exist_ok=True)

    if copy_to_catalog:
        CATALOG_DIR.mkdir(parents=True, exist_ok=True)

    to_copy = list(audit["new_valid"])
    if overwrite_conflicts:
        for slug, src_path, _, _, _, label in audit["conflicts"]:
            to_copy.append((slug, src_path, label))

    copied_count = 0
    for slug, src_path, label in to_copy:
        # Имя в нижнем регистре со стандартным расширением .webp
        target_name = f"{slug}.webp"
        game_target = icons_dir / target_name

        # 1. Копируем в игру
        shutil.copy2(src_path, game_target)

        # 2. Копируем в релизный каталог мастерской
        if copy_to_catalog:
            cat_target = CATALOG_DIR / target_name
            shutil.copy2(src_path, cat_target)

        copied_count += 1
        print(f"  ✅ Скопировано: {target_name} ({label})")

    return copied_count


def run_sync_interactive(source_path: Path = None):
    """Интерактивный сценарий для запуска из консоли или лаунчера."""
    game_dir = get_game_dir()
    if not game_dir.exists():
        print(f"❌ Папка игры не найдена: {game_dir}")
        print("Проверьте настройку 'project_game_dir' в settings.json.")
        return

    whitelist = get_game_whitelist(game_dir)

    # Если источник не задан, спрашиваем пользователя
    if source_path is None:
        print("\nВыберите источник для экспорта в игру:")
        print("  [1] Релизный каталог (output/_catalog/)")
        print("  [2] Выбрать конкретный лист из output/")
        choice = input("Ваш выбор [1]: ").strip()

        if choice == "2":
            output_dir = ROOT / "output"
            sheets = [
                d.name for d in output_dir.iterdir()
                if d.is_dir() and not d.name.startswith(("_", "."))
            ]
            if not sheets:
                print("❌ В папке output/ нет нарезанных листов.")
                return

            print("\nДоступные листы:")
            for idx, name in enumerate(sheets, 1):
                named_count = len(list((output_dir / name / "named").glob("*.webp"))) if (output_dir / name / "named").exists() else 0
                print(f"  [{idx:2}] {name:<30} (имён: {named_count})")

            s_choice = input(f"Номер листа (1..{len(sheets)}): ").strip()
            try:
                s_idx = int(s_choice) - 1
                if 0 <= s_idx < len(sheets):
                    source_path = output_dir / sheets[s_idx] / "named"
                    if not source_path.exists() or not list(source_path.glob("*.webp")):
                        # Фолбэк на сам лист, если named нет
                        source_path = output_dir / sheets[s_idx]
                else:
                    print("Неверный номер.")
                    return
            except ValueError:
                print("Отмена.")
                return
        else:
            source_path = CATALOG_DIR

    candidates = scan_candidates(source_path)
    if not candidates:
        print(f"\n⚠️ В источнике не найдено файлов иконок: {source_path}")
        return

    audit = audit_sync(candidates, game_dir, whitelist)
    print_audit_report(audit, str(source_path), game_dir)

    new_count = len(audit["new_valid"])
    conflict_count = len(audit["conflicts"])

    if new_count == 0 and conflict_count == 0:
        print("\n✨ Все иконки уже синхронизированы с игрой. Действий не требуется.")
        return

    overwrite_conflicts = False
    if conflict_count > 0:
        ans_c = input(f"\nПерезаписать {conflict_count} конфликтующих иконок из источника в игру? [y/N]: ").strip().lower()
        if ans_c in ("y", "yes", "д", "да"):
            overwrite_conflicts = True

    total_to_copy = new_count + (conflict_count if overwrite_conflicts else 0)
    if total_to_copy > 0:
        ans = input(f"\nПеренести {total_to_copy} иконок в проект Game? [y/N]: ").strip().lower()
        if ans in ("y", "yes", "д", "да"):
            print("\nКопирование...")
            copied = execute_sync(
                audit, game_dir, copy_to_catalog=True, overwrite_conflicts=overwrite_conflicts
            )
            print(f"\n🎉 Успешно перенесено в игру и каталог: {copied} иконок.")
        else:
            print("\nПеренос отменён пользователем.")
    else:
        print("\nПеренос отменён.")


def main():
    parser = argparse.ArgumentParser(description="Умный шлюз синхронизации иконок с игрой.")
    parser.add_argument("--source", type=str, help="Путь к исходной папке с иконками")
    parser.add_argument("--dry-run", action="store_true", help="Только аудит, без копирования")
    parser.add_argument("--yes", action="store_true", help="Автоподтверждение переноса новых иконок")
    args = parser.parse_args()

    src = Path(args.source) if args.source else None

    if args.dry_run and src:
        game_dir = get_game_dir()
        whitelist = get_game_whitelist(game_dir)
        candidates = scan_candidates(src)
        audit = audit_sync(candidates, game_dir, whitelist)
        print_audit_report(audit, str(src), game_dir)
        return

    run_sync_interactive(src)


if __name__ == "__main__":
    main()

