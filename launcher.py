"""
Меню запуска обработки иконок.

Вся русская консоль живёт ЗДЕСЬ (Python надёжно держит UTF-8 через reconfigure),
а .bat остаётся пустым ASCII-стартером — чтобы не воевать с кодировками cmd
(chcp/BOM/cp1251 — именно те «кракозябры», см. architecture.md §1).

В input/ можно класть НЕСКОЛЬКО листов со своими именами. При запуске выбираешь,
с каким работать; результаты идут в output/<имя_файла>/ (внутри opencv/, defringed/
и т.д.). Размер и формат итоговых иконок настраиваются ([5]) и помнятся между
запусками (settings.json).

Запуск: двойной клик по «Иконки.bat».
"""
import os
import sys
import json
from pathlib import Path

for stream in (sys.stdout, sys.stderr):
    if hasattr(stream, "reconfigure"):
        stream.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)

INPUT_DIR = ROOT / "input"
OUTPUT_DIR = ROOT / "output"
SETTINGS_FILE = ROOT / "settings.json"
IMAGE_EXT = {".png", ".webp", ".jpg", ".jpeg", ".bmp"}
DEFAULT_SETTINGS = {"size": 256, "format": "webp"}
ALL = "__ALL__"   # маркер «обрабатывать все листы по очереди»


# ---------- настройки (размер, формат) ----------

def load_settings():
    settings = dict(DEFAULT_SETTINGS)
    if SETTINGS_FILE.exists():
        try:
            data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                settings.update(data)
                try:
                    size = int(settings.get("size", 256))
                    if size < 16:
                        size = DEFAULT_SETTINGS["size"]
                except (ValueError, TypeError):
                    size = DEFAULT_SETTINGS["size"]

                fmt = str(settings.get("format", "webp"))
                if fmt not in ("webp", "png", "both"):
                    fmt = DEFAULT_SETTINGS["format"]

                settings["size"] = size
                settings["format"] = fmt
        except Exception:
            pass
    return settings


def save_settings(s):
    SETTINGS_FILE.write_text(json.dumps(s, ensure_ascii=False, indent=2),
                             encoding="utf-8")


def edit_settings(s):
    print(f"\nТекущее: размер {s['size']}px, формат {s['format']}")
    print("\nРазмер итоговой иконки (квадрат):")
    print("  [1] 256 — иконки   [2] 512 — спрайты   [3] 1024 — портреты   [4] свой")
    c = input("Размер (Enter — оставить): ").strip()
    if c == "1":
        s["size"] = 256
    elif c == "2":
        s["size"] = 512
    elif c == "3":
        s["size"] = 1024
    elif c == "4":
        v = input("Сторона в пикселях: ").strip()
        if v.isdigit() and int(v) >= 16:
            s["size"] = int(v)

    print("\nФормат файлов:")
    print("  [1] webp — легче в 2-4 раза (по умолч.)   [2] png   [3] оба")
    c = input("Формат (Enter — оставить): ").strip()
    if c == "1":
        s["format"] = "webp"
    elif c == "2":
        s["format"] = "png"
    elif c == "3":
        s["format"] = "both"

    save_settings(s)
    print(f"\nСохранено: размер {s['size']}px, формат {s['format']}")


# ---------- выбор исходника ----------

def list_sources():
    """Картинки верхнего уровня input/ (подпапки вроде input/enhance/ пропускаем)."""
    if not INPUT_DIR.exists():
        return []
    return sorted(
        p for p in INPUT_DIR.iterdir()
        if p.is_file() and p.suffix.lower() in IMAGE_EXT
    )


def select_source():
    """Возвращает выбранный файл-исходник, маркер ALL (все листы) или None."""
    sources = list_sources()
    if not sources:
        print("В папке input/ нет картинок. Положи туда лист(ы) с иконками "
              "(.png/.webp) и запусти снова.")
        return None
    if len(sources) == 1:
        print(f"Исходник один: {sources[0].name} — беру его.")
        return sources[0]
    print("\nЧто в папке input/:")
    for i, s in enumerate(sources, 1):
        print(f"  [{i}] {s.name}")
    print(f"  [A] ВСЕ листы сразу ({len(sources)} шт.) — по очереди")
    while True:
        choice = input("Выбери номер исходника (или A — все): ").strip().lower()
        if choice in ("a", "а", "all", "все"):   # лат. a и кир. а
            return ALL
        if choice.isdigit() and 1 <= int(choice) <= len(sources):
            return sources[int(choice) - 1]
        print("Не понял. Введи номер из списка или A.")


def work_dir_for(src):
    """Папка результатов для исходника: output/<имя_без_расширения>/."""
    return OUTPUT_DIR / src.stem


def targets(src):
    """Список (исходник, рабочая_папка) для обработки: один лист или все по очереди."""
    if src == ALL:
        return [(s, work_dir_for(s)) for s in list_sources()]
    return [(src, work_dir_for(src))]


def run_for_all(src, fn):
    """Применяет действие fn(исходник, рабочая_папка) ко всем целям по очереди.
    В пакетном режиме печатает шапку [n/всего] перед каждым листом."""
    tgts = targets(src)
    multi = len(tgts) > 1
    for idx, (s, work) in enumerate(tgts, 1):
        if multi:
            print(f"\n===== [{idx}/{len(tgts)}] {s.name} =====")
        fn(s, work)


# ---------- действия ----------

def cut_icons(src, work, settings):
    """Нарезка иконок из выбранного исходника → <work>/opencv/."""
    from process_opencv import process
    process(input_file=src, output_dir=work / "opencv",
            target_size=settings["size"], fmt=settings["format"])


def defringe_icons(work, settings):
    """Чистка края (defringe): перекрашивает светлую кайму, не срезая силуэт.
    Читает <work>/opencv/, пишет в <work>/defringed/ — оригинал не трогает.
    Заменяет прежние срезы внеш./внутр.: defringe чистит и контур, и полости."""
    import cv2
    from utils import (defringe, _save_webp, list_icon_files,
                       imread_unicode, imwrite_unicode)
    src = work / "opencv"
    files = list_icon_files(src)
    if not files:
        print(f"Нет нарезанных иконок в {src} — сначала нарежь лист [1].")
        return
    dst = work / "defringed"
    dst.mkdir(parents=True, exist_ok=True)
    fmt = settings["format"]
    want_png = fmt in ("png", "both")
    want_webp = fmt in ("webp", "both")
    for f in files:
        img = imread_unicode(str(f), cv2.IMREAD_UNCHANGED)
        if img is None or img.ndim != 3 or img.shape[2] != 4:
            continue
        out = defringe(img)
        base = dst / f.stem
        if want_png:
            imwrite_unicode(str(base) + ".png", out)
        if want_webp:
            _save_webp(str(base) + ".webp", out)
    print(f"Готово: {len(files)} иконок (defringe, {fmt}) → {dst}")


def name_icons(src, work, settings):
    """Назвать нарезку по списку имён рядом с листом (универсальный слой rename).

    Манифест <лист>.names.txt → раскладывает icon_NNN под этими именами в
    <work>/named/. Нет манифеста — пропускаем (нечем именовать). Предохранитель
    внутри apply_names: число имён ≠ числу иконок → НЕ пишем, печатаем расхождение.
    Источник — чистый defringed/ (если сделан), иначе сырая нарезка opencv/."""
    from rename import names_path_for, load_names, apply_names
    from utils import list_icon_files
    npath = names_path_for(src)
    if not npath.exists():
        print(f"Нет манифеста имён «{npath.name}» рядом с листом — пропускаю. "
              f"(Положи .names.txt: по имени в строке, или привяжи шаблон в окне.)")
        return
    defr = work / "defringed"
    src_dir = defr if list_icon_files(defr) else work / "opencv"
    src_label = "чистый край" if src_dir == defr else "нарезка"
    ok, msg = apply_names(src_dir, work / "named", load_names(npath))
    print(("✅ " if ok else "⚠ ") + f"[{src_label}] " + msg)


def analyze_result(work):
    """Анализ результата: отчёт о проблемных местах (ничего не меняет).
    Берёт defringed/ (если сделан), иначе сырую нарезку opencv/."""
    import analyze
    from utils import list_icon_files
    defr = work / "defringed"
    src_dir = defr if list_icon_files(defr) else work / "opencv"
    analyze.main(src_dir)


def open_work(work):
    if work.exists():
        os.startfile(work)
    else:
        print(f"Папки {work} ещё нет — сначала нарежь иконки [1].")


# ---------- меню ----------

def menu_text(src, settings):
    if src == ALL:
        head = f"Исходник: ВСЕ листы ({len(list_sources())} шт.) — по очереди"
        res = "Результаты: output\\<имя каждого листа>\\"
    else:
        head = f"Исходник: {src.name}"
        res = f"Результаты: output\\{src.stem}\\"
    return f"""
============================================
           ИКОНКИ — обработка листа
============================================

  {head}
  {res}
  Размер: {settings['size']}px   Формат: {settings['format']}

  [1] Нарезать иконки из листа
  [2] Чистка края (defringe — убирает кайму, не режет силуэт)
  [3] Добавить резкость (enhance)
  [4] Назвать иконки по списку (.names.txt → named/)
  [5] Анализ результата (отчёт о проблемах)
  [6] Настройки (размер, формат)
  [7] Сменить исходник
  [8] Открыть папку с результатом
  [9] Сверка с игрой (статус покрытия и дефицит арта)
  [10] Экспорт в игру (умный шлюз переноса арта в Game)
  [0] Выход
"""


def main():
    settings = load_settings()
    src = select_source()
    if src is None:
        input("\nEnter — выход...")
        return

    while True:
        print(menu_text(src, settings))
        choice = input("Введи цифру и нажми Enter: ").strip()
        if choice == "1":
            run_for_all(src, lambda s, w: cut_icons(s, w, settings))
            input("\nГотово. Enter — вернуться в меню...")
        elif choice == "2":
            run_for_all(src, lambda s, w: defringe_icons(w, settings))
            input("\nEnter — вернуться в меню...")
        elif choice == "3":
            import enhance
            mode = enhance.prompt_mode()   # режим спрашиваем один раз на всю очередь
            run_for_all(src, lambda s, w: enhance.process(
                mode, opencv_dir=w / "opencv", output_dir=w / "enhanced"))
            input("\nEnter — вернуться в меню...")
        elif choice == "4":
            run_for_all(src, lambda s, w: name_icons(s, w, settings))
            input("\nEnter — вернуться в меню...")
        elif choice == "5":
            run_for_all(src, lambda s, w: analyze_result(w))
            input("\nEnter — вернуться в меню...")
        elif choice == "6":
            edit_settings(settings)
            input("\nEnter — вернуться в меню...")
        elif choice == "7":
            new_src = select_source()
            if new_src is not None:
                src = new_src
        elif choice == "8":
            if src == ALL:
                OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
                os.startfile(OUTPUT_DIR)
            else:
                open_work(work_dir_for(src))
        elif choice == "9":
            import check_icons
            check_icons.main()
            input("\nEnter — вернуться в меню...")
        elif choice == "10":
            import sync_to_game
            sheet_named = (work_dir_for(src) / "named") if src != ALL else None
            if sheet_named and sheet_named.exists() and list(sheet_named.glob("*.webp")):
                sync_to_game.run_sync_interactive(sheet_named)
            else:
                sync_to_game.run_sync_interactive()
            input("\nEnter — вернуться в меню...")
        elif choice == "0":
            return
        else:
            print("Не понял. Введи число из меню (0–10).")


if __name__ == "__main__":
    main()
