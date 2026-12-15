# -*- coding: utf-8 -*-
# Copyright (C) 2026 suprun
# SPDX-License-Identifier: GPL-3.0-or-later
"""Комплексний патчер БГД (v1.0 -> v1.1 за ПКМУ № 1557) для QGIS 3.16–4.99:
1. Створює резервні копії function_zoning_in_old та function_zoning_pr_old у GeoPackage.
2. Перебудовує схеми function_zoning_in, function_zoning_pr та створює function_zones
   із перенесенням об'єктів зі старого function_zoning_pr, коректним очищенням
   R-tree індексів і тригерів та заповненням gpkg_data_columns.
3. Оновлює довідник _clasiffier (формат «код - назва»).
4. Застосовує окремі стилі (function_zones.qml, function_zoning_in.qml, function_zoning_pr.qml)
   з прив'язкою ValueRelation до обраного GeoPackage та записує їх у layer_styles.
"""

import os
import sqlite3
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

from qgis.PyQt.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QProgressBar,
    QVBoxLayout,
)
from qgis.PyQt.QtCore import QItemSelectionModel, QTimer, Qt, pyqtSignal
from qgis.PyQt.QtXml import QDomDocument
from qgis.core import (
    QgsApplication,
    QgsCoordinateTransformContext,
    QgsFeature,
    QgsGeometry,
    QgsProject,
    QgsMapLayerStyle,
    QgsProviderRegistry,
    QgsTask,
    QgsVectorFileWriter,
    QgsVectorLayer,
    QgsWkbTypes,
)
from qgis.utils import iface

REQUIRED_TABLES = {
    "_clasiffier",
    "function_zoning_in",
    "function_zoning_pr",
}

FUNCTION_PR_ENUM = [
    ("0", "Без зміни функціонального призначення"),
    ("1", "Зі зміною функціонального призначення на короткостроковий період"),
    ("2", "Зі зміною функціонального призначення на середньостроковий період"),
    ("3", "Зі зміною функціонального призначення на довгострокову перспективу"),
]

FUNCTION_IN_ENUM = [
    ("00000.0", "території без визначеної функції використання"),
    ("10100.0", "території житлової забудови"),
    ("10101.0", "території житлової багатоквартирної забудови"),
    ("10102.0", "території житлової садибної забудови"),
    ("10103.0", "території дачної забудови"),
    ("10200.0", "території громадської забудови"),
    ("10201.0", "території адміністративно-офісної забудови"),
    ("10202.0", "території закладів освіти"),
    ("10203.0", "території закладів охорони здоров’я та соціального захисту"),
    ("10204.0", "території закладів культури та дозвілля"),
    ("10204.1", "території закладів культури та мистецтва"),
    ("10204.2", "території культових закладів"),
    ("10204.3", "території розважальних комплексів та закладів"),
    ("10205.0", "території закладів торгівлі, громадського харчування та побутового обслуговування"),
    ("10206.0", "території багатофункціональних центрів"),
    ("10207.0", "території спортивних закладів"),
    ("20100.0", "території виробничих підприємств"),
    ("20101.0", "території промислових підприємств"),
    ("20102.0", "території сільськогосподарських підприємств"),
    ("20103.0", "території рибогосподарських підприємств"),
    ("20104.0", "території лісогосподарських підприємств"),
    ("20200.0", "території об’єктів інженерної інфраструктури"),
    ("20300.0", "території вулиць та доріг"),
    ("20400.0", "території інноваційних комплексів"),
    ("20500.0", "території комунальної забудови"),
    ("20501.0", "території складування та утилізації відходів"),
    ("20502.0", "території житлово-експлуатаційних організацій"),
    ("20503.0", "території кладовищ та крематоріїв"),
    ("20504.0", "території захоронення трупів тварин"),
    ("20600.0", "території транспортно-складської забудови"),
    ("20601.0", "території зовнішнього транспорту"),
    ("20601.1", "території автомобільного транспорту"),
    ("20601.2", "території залізничного транспорту"),
    ("20601.3", "території повітряного транспорту"),
    ("20601.4", "території водного транспорту"),
    ("20601.5", "території магістральних трубопроводів"),
    ("20602.0", "території транспортних підприємств"),
    ("20603.0", "території логістичних центрів, складів та баз"),
    ("20604.0", "території автостоянок і гаражів"),
    ("20605.0", "території закладів з обслуговування автотранспортних засобів"),
    ("20700.0", "території спецпризначення"),
    ("30100.0", "сільськогосподарські території"),
    ("30101.0", "території під ріллею та перелогами"),
    ("30102.0", "території під багаторічними насадженнями"),
    ("30103.0", "території для городництва"),
    ("30104.0", "території для сінокосіння та випасання худоби"),
    ("30104.1", "території для сінокосіння"),
    ("30104.2", "території для випасання худоби"),
    ("30105.0", "території під полезахисними лісовими смугами"),
    ("40100.0", "рекреаційно-туристичні території"),
    ("40101.0", "території санаторно-курортних та оздоровчих закладів"),
    ("40102.0", "території рекреаційно-туристичних закладів та рекреаційного житла"),
    ("40103.0", "території природних ландшафтів, призначені для рекреаційних цілей"),
    ("40104.0", "території пляжів"),
    ("40200.0", "території лісів"),
    ("40201.0", "захисні ліси"),
    ("40202.0", "рекреаційно-оздоровчі ліси"),
    ("40203.0", "ліси природоохоронного, наукового, історико-культурного призначення"),
    ("40204.0", "експлуатаційні ліси"),
    ("40300.0", "озеленені території"),
    ("40301.0", "зелені насадження загального користування"),
    ("40302.0", "зелені насадження спеціального призначення"),
    ("40400.0", "поверхневі води/водні об’єкти"),
    ("40500.0", "території природно-заповідного фонду, вилучені з господарського використання"),
    ("40600.0", "території природних ландшафтів, призначені для проведення науково-дослідних робіт"),
    ("40700.0", "території лісомисливських господарств"),
]

FUNCTION_ZONE_ENUM = [item for item in FUNCTION_IN_ENUM if item[0] != "00000.0"]

PRECISE_ENUM = [
    ("0", "не визначено"),
    ("1", "схема"),
    ("5", "5 см"),
    ("10", "10 см"),
    ("20", "20 см"),
    ("25", "25 см"),
    ("30", "30 см"),
    ("50", "50 см"),
    ("100", "1 м"),
    ("150", "1,5 м"),
    ("200", "2 м"),
    ("250", "2,5 м"),
    ("500", "масштабу 1:500"),
    ("1000", "масштабу 1:1000"),
    ("2000", "масштабу 1:2000"),
    ("5000", "масштабу 1:5000"),
    ("10000", "масштабу 1:10000"),
]

LAYER_ALIASES = {
    "function_zoning_in": "Функціональне використання територій існуюче",
    "function_zoning_pr": "Функціональне призначення територій проєктне",
    "function_zones": "Функціональні зони",
}

DATA_COLUMNS_SPEC = {
    "function_zoning_in": [
        ("guid", "GUID", "Globally Unique Identifier", None),
        ("class", "класифікаційний код", "згідно Класифікатора об’єктів містобудування", None),
        ("katotth", "КАТОТТГ", "згідно Кодифікатора адміністративно-територіальних одиниць та територій територіальних громад", None),
        ("koatuu", "КОАТУУ", "згідно Класифікатора об’єктів адміністративно-територіальних одиниць України", None),
        ("note", "примітка", "заповнюється довільно за потреби", None),
        ("strategy", "підрозділ Стратегії просторового розвитку території", "номер підрозділу Стратегії за фактичною нумерацією в її структурі", None),
        ("plan", "проєктне рішення Плану реалізації", "номер проєктного рішення в Плані реалізації відповідної містобудівної документації", None),
        ("label", "підпис об’єкта", "заповнюється довільно за потреби", None),
        ("precise", "точність відображення", "", "precise"),
        ("source", "джерело даних", "вказується джерело вихідних даних або містобудівна документація, проєктним рішенням якої є відповідний об’єкт", None),
        ("type", "функціональне використання території", "згідно із додатком 60 до Порядку ведення Державного земельного кадастру", "function_in"),
        ("co_guid", "GUID комплексного об’єкта містобудування", "за доцільності зазначається GUID комплексного об’єкта містобудування", None),
    ],
    "function_zoning_pr": [
        ("guid", "GUID", "Globally Unique Identifier", None),
        ("class", "класифікаційний код", "згідно Класифікатора об’єктів містобудування", None),
        ("katotth", "КАТОТТГ", "згідно Кодифікатора адміністративно-територіальних одиниць та територій територіальних громад", None),
        ("koatuu", "КОАТУУ", "згідно Класифікатора об’єктів адміністративно-територіальних одиниць України", None),
        ("note", "примітка", "заповнюється довільно за потреби", None),
        ("strategy", "підрозділ Стратегії просторового розвитку території", "номер підрозділу Стратегії за фактичною нумерацією в її структурі", None),
        ("plan", "проєктне рішення Плану реалізації", "номер проєктного рішення в Плані реалізації відповідної містобудівної документації", None),
        ("label", "підпис об’єкта", "заповнюється довільно за потреби", None),
        ("precise", "точність відображення", "", "precise"),
        ("source", "джерело даних", "вказується джерело вихідних даних або містобудівна документація, проєктним рішенням якої є відповідний об’єкт", None),
        ("type", "функціональне призначення території", "згідно із додатком 60 до Порядку ведення Державного земельного кадастру", "function_zone"),
        ("pr_st", "проєктний статус", "", "function_pr"),
        ("co_guid", "GUID комплексного об’єкта містобудування", "за доцільності зазначається GUID комплексного об’єкта містобудування", None),
    ],
    "function_zones": [
        ("guid", "GUID", "Globally Unique Identifier", None),
        ("class", "класифікаційний код", "згідно Класифікатора об’єктів містобудування", None),
        ("katotth", "КАТОТТГ", "згідно Кодифікатора адміністративно-територіальних одиниць та територій територіальних громад", None),
        ("koatuu", "КОАТУУ", "згідно Класифікатора об’єктів адміністративно-територіальних одиниць України", None),
        ("note", "примітка", "заповнюється довільно за потреби", None),
        ("strategy", "підрозділ Стратегії просторового розвитку території", "номер підрозділу Стратегії за фактичною нумерацією в її структурі", None),
        ("plan", "проєктне рішення Плану реалізації", "номер проєктного рішення в Плані реалізації відповідної містобудівної документації", None),
        ("label", "підпис об’єкта", "заповнюється довільно за потреби", None),
        ("precise", "точність відображення", "", "precise"),
        ("source", "джерело даних", "вказується джерело вихідних даних або містобудівна документація, проєктним рішенням якої є відповідний об’єкт", None),
        ("type", "функціональне призначення", "згідно із додатком 60 до Порядку ведення Державного земельного кадастру", "function_zone"),
        ("bld_coef", "максимально допустимий відсоток забудови, %", "для функціональних зон, що не передбачають забудову, значення — 0", None),
        ("pop_dens", "максимальна щільність населення в межах житлової забудови, осіб/га", "для функціональних зон, що не передбачають розміщення населення, значення — 0", None),
        ("height", "гранична висота будівель, м", "для функціональних зон, що не передбачають забудову, значення — 0", None),
        ("stores", "гранична поверховість", "для функціональних зон, що не передбачають забудову, значення — 0", None),
        ("gr_per", "мінімальний відсоток озеленення, %", "", None),
        ("res_un", "максимальна кількість житлових одиниць", "доцільність заповнення на розсуд розробника або за наявності додаткових вимог в завданні", None),
        ("res_ar", "максимальна загальна площа приміщень житлового призначення, кв. м", "доцільність заповнення на розсуд розробника або за наявності додаткових вимог в завданні", None),
        ("pub_ar", "максимальна загальна площа приміщень громадського призначення, кв. м", "доцільність заповнення на розсуд розробника або за наявності додаткових вимог в завданні", None),
    ],
}

DDL_TEMPLATES = {
    "function_zoning_in": '''
        CREATE TABLE "function_zoning_in" (
            "fid" INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,
            "geom" MULTIPOLYGON,
            "guid" TEXT,
            "class" TEXT(10),
            "katotth" TEXT(20),
            "koatuu" TEXT(10),
            "note" TEXT,
            "strategy" TEXT(255),
            "plan" TEXT(255),
            "label" TEXT(255),
            "precise" MEDIUMINT,
            "source" TEXT(255),
            "type" TEXT(7),
            "co_guid" TEXT
        )
    ''',
    "function_zoning_pr": '''
        CREATE TABLE "function_zoning_pr" (
            "fid" INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,
            "geom" MULTIPOLYGON,
            "guid" TEXT,
            "class" TEXT(10),
            "katotth" TEXT(20),
            "koatuu" TEXT(10),
            "note" TEXT,
            "strategy" TEXT(255),
            "plan" TEXT(255),
            "label" TEXT(255),
            "precise" MEDIUMINT,
            "source" TEXT(255),
            "type" TEXT(7),
            "pr_st" MEDIUMINT,
            "co_guid" TEXT
        )
    ''',
    "function_zones": '''
        CREATE TABLE "function_zones" (
            "fid" INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,
            "geom" MULTIPOLYGON,
            "guid" TEXT,
            "class" TEXT(10),
            "katotth" TEXT(20),
            "koatuu" TEXT(10),
            "note" TEXT,
            "strategy" TEXT(255),
            "plan" TEXT(255),
            "label" TEXT(255),
            "precise" MEDIUMINT,
            "source" TEXT(255),
            "type" TEXT(7),
            "bld_coef" REAL,
            "pop_dens" REAL,
            "height" REAL,
            "stores" MEDIUMINT,
            "gr_per" REAL,
            "res_un" REAL,
            "res_ar" REAL,
            "pub_ar" REAL
        )
    ''',
}


# ---------------------------------------------------------------------------
# 1. ПОШУК ТА ДУБЛЮВАННЯ ШАРІВ
# ---------------------------------------------------------------------------
def resolve_assets_dir(target_gpkg=None):
    """Повертає каталог зі скриптом, GeoPackage або проєктом QGIS, де лежать QML-стилі."""
    style_files = ("function_zones.qml", "function_zoning_in.qml", "function_zoning_pr.qml")
    candidates = []
    try:
        candidates.append(Path(__file__).resolve().parent)
    except NameError:
        pass
    if target_gpkg:
        candidates.append(Path(target_gpkg).resolve().parent)
    proj_file = QgsProject.instance().fileName()
    if proj_file:
        candidates.append(Path(proj_file).resolve().parent)
    candidates.append(Path.cwd())

    for d in candidates:
        if any((d / fname).exists() for fname in style_files):
            return d
    return candidates[0]


def connect_gpkg(gpkg_path):
    return sqlite3.connect(gpkg_path, timeout=30.0)


def expected_layer_field_names(table):
    return ["fid"] + [col_name for col_name, _, _, _ in DATA_COLUMNS_SPEC[table]]


def open_gpkg_layer(gpkg_path, table, name=None):
    layer_options = QgsVectorLayer.LayerOptions()
    layer_options.loadDefaultStyle = False
    return QgsVectorLayer(
        f"{gpkg_path}|layername={table}",
        name or LAYER_ALIASES.get(table, table),
        "ogr",
        layer_options,
    )


def find_matching_gpkgs_in_project():
    project = QgsProject.instance()
    gpkg_paths = set()

    for layer in project.mapLayers().values():
        if not isinstance(layer, QgsVectorLayer):
            continue
        source = layer.source().split("|")[0]
        if source.lower().endswith(".gpkg") and os.path.exists(source):
            gpkg_paths.add(os.path.abspath(source))

    valid_gpkgs = []
    for path in sorted(gpkg_paths):
        try:
            conn = connect_gpkg(path)
            cur = conn.cursor()
            cur.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'view')")
            tables = {row[0] for row in cur.fetchall()}
            conn.close()
            if REQUIRED_TABLES.issubset(tables):
                valid_gpkgs.append(path)
        except Exception:
            continue

    return valid_gpkgs


def duplicate_layer_in_gpkg(gpkg_path, src_layer_name, dst_layer_name):
    uri = f"{gpkg_path}|layername={src_layer_name}"
    layer_options = QgsVectorLayer.LayerOptions()
    layer_options.loadDefaultStyle = False
    src_layer = QgsVectorLayer(uri, src_layer_name, "ogr", layer_options)
    if not src_layer.isValid():
        raise RuntimeError(f"Не вдалося відкрити шар {src_layer_name} у {gpkg_path}")

    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    options.layerName = dst_layer_name
    options.actionOnExistingFile = QgsVectorFileWriter.CreateOrOverwriteLayer
    writer = getattr(
        QgsVectorFileWriter, "writeAsVectorFormatV3",
        QgsVectorFileWriter.writeAsVectorFormatV2,
    )
    result = writer(
        src_layer, gpkg_path, QgsCoordinateTransformContext(), options,
    )
    if result[0] != QgsVectorFileWriter.NoError:
        raise RuntimeError(
            f"Помилка дублювання {src_layer_name} -> {dst_layer_name}: "
            f"{result[1]}"
        )


# ---------------------------------------------------------------------------
# 2. ОНОВЛЕННЯ ТАБЛИЦЬ GPKG ТА КЛАСИФІКАТОРІВ
# ---------------------------------------------------------------------------
def ensure_gpkg_schema_tables(cur):
    cur.execute("""
        CREATE TABLE IF NOT EXISTS gpkg_data_columns (
            table_name TEXT NOT NULL,
            column_name TEXT NOT NULL,
            name TEXT,
            title TEXT,
            description TEXT,
            mime_type TEXT,
            constraint_name TEXT,
            CONSTRAINT pk_gdc PRIMARY KEY (table_name, column_name),
            CONSTRAINT gdc_tn UNIQUE (table_name, name)
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS gpkg_data_column_constraints (
            constraint_name TEXT NOT NULL,
            constraint_type TEXT NOT NULL,
            value TEXT,
            min NUMERIC,
            min_is_inclusive BOOLEAN,
            max NUMERIC,
            max_is_inclusive BOOLEAN,
            description TEXT,
            CONSTRAINT gdcc_ntv UNIQUE (constraint_name, constraint_type, value)
        )
    """)
    cur.execute("""
        INSERT OR IGNORE INTO gpkg_extensions (table_name, column_name, extension_name, definition, scope)
        VALUES
            ('gpkg_data_columns', NULL, 'gpkg_schema', 'http://www.geopackage.org/spec121/#extension_schema', 'read-write'),
            ('gpkg_data_column_constraints', NULL, 'gpkg_schema', 'http://www.geopackage.org/spec121/#extension_schema', 'read-write')
    """)


def drop_table_and_rtree(cur, tbl_name):
    """Безпечно видаляє R-tree тригери, віртуальні таблиці та саму таблицю без побічних ефектів RENAME."""
    for suffix in ("_insert", "_update", "_update1", "_update2", "_update3", "_update4", "_update5", "_update6", "_update7", "_delete"):
        cur.execute(f'DROP TRIGGER IF EXISTS "rtree_{tbl_name}_geom{suffix}"')
    for suffix in ("", "_node", "_parent", "_rowid"):
        cur.execute(f'DROP TABLE IF EXISTS "rtree_{tbl_name}_geom{suffix}"')
    cur.execute("DELETE FROM gpkg_extensions WHERE table_name = ?", (tbl_name,))
    cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='gpkg_ogr_contents'")
    if cur.fetchone() is not None:
        cur.execute("DELETE FROM gpkg_ogr_contents WHERE table_name = ?", (tbl_name,))
    cur.execute(f'DROP TABLE IF EXISTS "{tbl_name}"')


def remove_gpkg_layer(gpkg_path, tbl_name):
    """Повністю видаляє тимчасовий шар і його метадані з GeoPackage."""
    conn = connect_gpkg(gpkg_path)
    try:
        with conn:
            cur = conn.cursor()
            drop_table_and_rtree(cur, tbl_name)
            cur.execute("DELETE FROM gpkg_contents WHERE table_name = ?", (tbl_name,))
            cur.execute("DELETE FROM gpkg_geometry_columns WHERE table_name = ?", (tbl_name,))
            for meta_tbl, col in (
                ("gpkg_data_columns", "table_name"),
                ("gpkg_metadata_reference", "table_name"),
                ("sqlite_sequence", "name"),
            ):
                cur.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
                    (meta_tbl,),
                )
                if cur.fetchone() is not None:
                    cur.execute(f'DELETE FROM "{meta_tbl}" WHERE "{col}" = ?', (tbl_name,))
    finally:
        conn.close()


def layer_has_z(gpkg_path, tbl_name, cur):
    """Визначає, чи має таблиця GeoPackage Z-координату (PolygonZ / MultiPolygonZ)."""
    cur.execute("SELECT geometry_type_name, z FROM gpkg_geometry_columns WHERE table_name = ?", (tbl_name,))
    row = cur.fetchone()
    if row and (row[1] == 1 or "Z" in (row[0] or "").upper()):
        return True
    layer_options = QgsVectorLayer.LayerOptions()
    layer_options.loadDefaultStyle = False
    vlayer = QgsVectorLayer(
        f"{gpkg_path}|layername={tbl_name}", tbl_name, "ogr", layer_options,
    )
    has_z = vlayer.isValid() and QgsWkbTypes.hasZ(vlayer.wkbType())
    del vlayer
    return has_z


def layer_is_multi(gpkg_path, tbl_name, cur):
    """Визначає, чи має таблиця GeoPackage мультиполігональний тип геометрії."""
    cur.execute("SELECT geometry_type_name FROM gpkg_geometry_columns WHERE table_name = ?", (tbl_name,))
    row = cur.fetchone()
    if row and row[0]:
        return "MULTI" in row[0].upper()
    layer_options = QgsVectorLayer.LayerOptions()
    layer_options.loadDefaultStyle = False
    vlayer = QgsVectorLayer(
        f"{gpkg_path}|layername={tbl_name}", tbl_name, "ogr", layer_options,
    )
    is_multi = vlayer.isValid() and QgsWkbTypes.isMultiType(vlayer.wkbType())
    del vlayer
    return is_multi


def is_null_attr(val):
    return val is None or (hasattr(val, "isNull") and val.isNull())


def resolve_fallback_koatuu(gpkg_path):
    """Повертає резервний код КОАТУУ з метаданих проєкту або суміжних шарів GeoPackage."""
    conn = connect_gpkg(gpkg_path)
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('table', 'view') "
            "AND name LIKE 'UA%_metadata' ORDER BY name"
        )
        for (meta_tbl,) in cur.fetchall():
            cur.execute(f'PRAGMA table_info("{meta_tbl}")')
            cols = {row[1] for row in cur.fetchall()}
            for col in ("settl_koatuu", "hromada_koatuu"):
                if col not in cols:
                    continue
                cur.execute(
                    f'SELECT TRIM(CAST("{col}" AS TEXT)) FROM "{meta_tbl}" '
                    f'WHERE "{col}" IS NOT NULL AND TRIM(CAST("{col}" AS TEXT)) != "" '
                    f'AND TRIM(CAST("{col}" AS TEXT)) != "0" LIMIT 1'
                )
                row = cur.fetchone()
                if row and row[0]:
                    return row[0]

        for tbl_name in ("function_zoning_in", "function_zoning_pr", "dpt_area", "settlement", "hromada"):
            cur.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
                (tbl_name,),
            )
            if cur.fetchone() is None:
                continue
            cur.execute(f'PRAGMA table_info("{tbl_name}")')
            cols = {row[1] for row in cur.fetchall()}
            if "koatuu" not in cols:
                continue
            cur.execute(
                f'SELECT TRIM(CAST("koatuu" AS TEXT)) FROM "{tbl_name}" '
                'WHERE "koatuu" IS NOT NULL AND TRIM(CAST("koatuu" AS TEXT)) != "" '
                'AND TRIM(CAST("koatuu" AS TEXT)) != "0" LIMIT 1'
            )
            row = cur.fetchone()
            if row and row[0]:
                return row[0]
        return None
    finally:
        conn.close()


def should_migrate_existing_function_zones(gpkg_path):
    """Визначає, чи потрібно при повторному патчі зберегти наявний шар function_zones."""
    conn = connect_gpkg(gpkg_path)
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='function_zones'"
        )
        if cur.fetchone() is None:
            return False
        cur.execute('SELECT COUNT(*) FROM "function_zones"')
        if cur.fetchone()[0] <= 0:
            return False
        cur.execute('PRAGMA table_info("function_zoning_pr")')
        pr_cols = {row[1] for row in cur.fetchall()}
        return "bld_coef" not in pr_cols
    finally:
        conn.close()


def migrate_layer_features(gpkg_path, src_tbl, dst_tbl, target_has_z,
                           progress_callback=None, regenerate_guid=False,
                           fallback_koatuu=None, target_is_multi=True):
    """Переносить об'єкти зі старого шару, приводить геометрію до потрібного типу та дозаповнює поля."""
    layer_options = QgsVectorLayer.LayerOptions()
    layer_options.loadDefaultStyle = False
    src_layer = QgsVectorLayer(
        f"{gpkg_path}|layername={src_tbl}", src_tbl, "ogr", layer_options,
    )
    dst_layer = QgsVectorLayer(
        f"{gpkg_path}|layername={dst_tbl}", dst_tbl, "ogr", layer_options,
    )
    if not src_layer.isValid() or not dst_layer.isValid():
        raise RuntimeError(f"Не вдалося відкрити шари для перенесення даних: {src_tbl} -> {dst_tbl}")

    dst_fields = dst_layer.fields()
    dst_names = dst_fields.names()
    src_names = set(src_layer.fields().names())
    new_feats = []
    fz_float_required = {"bld_coef", "pop_dens", "height", "gr_per"}

    feature_count = max(src_layer.featureCount(), 1)
    for number, old_f in enumerate(src_layer.getFeatures(), start=1):
        nf = QgsFeature(dst_fields)
        if old_f.hasGeometry() and not old_f.geometry().isEmpty():
            geom = QgsGeometry(old_f.geometry())
            if target_is_multi:
                geom.convertToMultiType()
            elif QgsWkbTypes.isMultiType(geom.wkbType()):
                parts = geom.asGeometryCollection()
                if len(parts) > 1:
                    raise RuntimeError(
                        f"Об'єкт fid={old_f.id()} у {src_tbl} містить {len(parts)} "
                        "контурів (MultiPolygon). Увімкніть перетворення на MultiPolygon."
                    )
                if len(parts) == 1:
                    geom = parts[0]
            has_z = QgsWkbTypes.hasZ(geom.wkbType())
            if target_has_z and not has_z:
                abstract_geom = geom.get()
                if abstract_geom is not None:
                    abstract_geom.addZValue(0.0)
            elif not target_has_z and has_z:
                abstract_geom = geom.get()
                if abstract_geom is not None:
                    abstract_geom.dropZValue()
            nf.setGeometry(geom)

        for fn in dst_names:
            if fn == "fid":
                if "fid" in src_names:
                    fid_val = old_f["fid"]
                    if isinstance(fid_val, int) and not isinstance(fid_val, bool):
                        nf.setAttribute("fid", fid_val)
            elif fn == "guid" and regenerate_guid:
                nf.setAttribute("guid", f"{{{uuid.uuid4()}}}")
            elif fn == "koatuu":
                koatuu_val = old_f["koatuu"] if "koatuu" in src_names else None
                if not is_null_attr(koatuu_val) and str(koatuu_val).strip() != "":
                    nf.setAttribute("koatuu", str(koatuu_val).strip())
                elif fallback_koatuu:
                    nf.setAttribute("koatuu", fallback_koatuu)
            elif dst_tbl == "function_zones" and fn == "stores":
                val = old_f[fn] if fn in src_names else None
                if not is_null_attr(val) and str(val).strip() != "":
                    nf.setAttribute(fn, val)
                else:
                    nf.setAttribute(fn, 0)
            elif dst_tbl == "function_zones" and fn in fz_float_required:
                val = old_f[fn] if fn in src_names else None
                if not is_null_attr(val) and str(val).strip() != "":
                    nf.setAttribute(fn, val)
                else:
                    nf.setAttribute(fn, 0.0)
            elif fn in src_names:
                nf.setAttribute(fn, old_f[fn])
        new_feats.append(nf)
        if len(new_feats) >= 1000:
            ok, _ = dst_layer.dataProvider().addFeatures(new_feats)
            if not ok:
                raise RuntimeError(
                    f"Помилка перенесення об'єктів у {dst_tbl}: "
                    f"{dst_layer.dataProvider().error().message()}"
                )
            new_feats.clear()
            if progress_callback is not None:
                progress_callback(min(number / feature_count, 1.0))

    if new_feats:
        ok, _ = dst_layer.dataProvider().addFeatures(new_feats)
        if not ok:
            err = dst_layer.dataProvider().error().message()
            raise RuntimeError(f"Помилка перенесення об'єктів у {dst_tbl}: {err}")
    dst_layer.updateExtents()
    if progress_callback is not None:
        progress_callback(1.0)


def patch_gpkg_tables_and_metadata(gpkg_path, progress_callback=None,
                                   backup_suffix="_old",
                                   preserve_existing_fz=False,
                                   fallback_koatuu=None,
                                   convert_to_multi=True):
    conn = connect_gpkg(gpkg_path)
    try:
        cur = conn.cursor()

        cur.execute("SELECT srs_id FROM gpkg_geometry_columns WHERE table_name = 'function_zoning_in'")
        row = cur.fetchone()

        srs_by_table = {}
        z_by_table = {}
        multi_by_table = {}
        for tbl_name in ("function_zoning_in", "function_zoning_pr"):
            z_by_table[tbl_name] = 1 if layer_has_z(gpkg_path, tbl_name, cur) else 0
            default_srs_id = (
                row[0]
                if (row and row[0] is not None)
                else (5560 if z_by_table[tbl_name] else 5561)
            )
            cur.execute("SELECT srs_id FROM gpkg_geometry_columns WHERE table_name = ?", (tbl_name,))
            srs_row = cur.fetchone()
            srs_by_table[tbl_name] = (
                srs_row[0]
                if (srs_row and srs_row[0] is not None)
                else default_srs_id
            )
            multi_by_table[tbl_name] = (
                True if convert_to_multi else layer_is_multi(gpkg_path, tbl_name, cur)
            )

        if preserve_existing_fz:
            cur.execute("SELECT srs_id FROM gpkg_geometry_columns WHERE table_name = 'function_zones'")
            fz_srs_row = cur.fetchone()
            srs_by_table["function_zones"] = fz_srs_row[0] if fz_srs_row else srs_by_table["function_zoning_pr"]
            z_by_table["function_zones"] = 1 if layer_has_z(gpkg_path, "function_zones", cur) else 0
            multi_by_table["function_zones"] = (
                True if convert_to_multi else layer_is_multi(gpkg_path, "function_zones", cur)
            )
        else:
            srs_by_table["function_zones"] = srs_by_table["function_zoning_pr"]
            z_by_table["function_zones"] = z_by_table["function_zoning_pr"]
            multi_by_table["function_zones"] = multi_by_table["function_zoning_pr"]

        ensure_gpkg_schema_tables(cur)

        # 1. Довідники обмежень (enum)
        cur.execute(
            "DELETE FROM gpkg_data_column_constraints WHERE constraint_name IN ('function_in', 'function_pr', 'function_zone', 'precise')"
        )
        for cname, enum_list in [
            ("function_in", FUNCTION_IN_ENUM),
            ("function_pr", FUNCTION_PR_ENUM),
            ("function_zone", FUNCTION_ZONE_ENUM),
            ("precise", PRECISE_ENUM),
        ]:
            for val, desc in enum_list:
                cur.execute(
                    "INSERT INTO gpkg_data_column_constraints (constraint_name, constraint_type, value, description) VALUES (?, 'enum', ?, ?)",
                    (cname, val, desc),
                )

        # 2. Перестворення порожніх просторових таблиць із потрібними SRS та виміром Z
        for tbl_name in ("function_zoning_in", "function_zoning_pr", "function_zones"):
            drop_table_and_rtree(cur, tbl_name)
            geom_type_name = "MULTIPOLYGON" if multi_by_table[tbl_name] else "POLYGON"
            ddl = DDL_TEMPLATES[tbl_name].replace(
                '"geom" MULTIPOLYGON,', f'"geom" {geom_type_name},',
            )
            cur.execute(ddl)

            tbl_srs_id = srs_by_table[tbl_name]
            tbl_z = z_by_table[tbl_name]

            cur.execute(
                """
                INSERT OR REPLACE INTO gpkg_contents (table_name, data_type, identifier, description, srs_id)
                VALUES (?, 'features', ?, 'Функціональне зонування території', ?)
                """,
                (tbl_name, tbl_name, tbl_srs_id),
            )
            cur.execute(
                """
                INSERT OR REPLACE INTO gpkg_geometry_columns (table_name, column_name, geometry_type_name, srs_id, z, m)
                VALUES (?, 'geom', ?, ?, ?, 0)
                """,
                (tbl_name, geom_type_name, tbl_srs_id, tbl_z),
            )

            cur.execute("DELETE FROM gpkg_data_columns WHERE table_name = ?", (tbl_name,))
            for col_name, title, desc, constraint in DATA_COLUMNS_SPEC[tbl_name]:
                cur.execute(
                    """
                    INSERT INTO gpkg_data_columns (table_name, column_name, name, title, description, constraint_name)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (tbl_name, col_name, col_name, title, desc, constraint),
                )

        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    # 3. Перенесення об'єктів із резервних таблиць з конвертацією у MultiPolygon(Z)
    fz_migration = (
        ("function_zones__patch_tmp", "function_zones", False)
        if preserve_existing_fz
        else ("function_zoning_pr" + backup_suffix, "function_zones", True)
    )
    migrations = (
        ("function_zoning_in" + backup_suffix, "function_zoning_in", False),
        ("function_zoning_pr" + backup_suffix, "function_zoning_pr", False),
        fz_migration,
    )
    total_migrations = float(len(migrations))
    for index, (src_table, dst_table, regen_guid) in enumerate(migrations):
        callback = None
        if progress_callback is not None:
            callback = lambda fraction, index=index: progress_callback(
                (index + fraction) / total_migrations
            )
        migrate_layer_features(
            gpkg_path, src_table, dst_table,
            bool(z_by_table[dst_table]),
            progress_callback=callback,
            regenerate_guid=regen_guid,
            fallback_koatuu=fallback_koatuu,
            target_is_multi=bool(multi_by_table[dst_table]),
        )


def patch_clasiffiers_in_gpkg(gpkg_path):
    """Оновлює довідник _clasiffier до редакції ПКМУ № 1557 (формат «код - назва»)."""
    conn = connect_gpkg(gpkg_path)
    try:
        with conn:
            cur = conn.cursor()
            cur.execute(
                'DELETE FROM "_clasiffier" WHERE "name_eng" IN '
                "('function_zone', 'function_zone_code', 'function_zone_class')"
            )
            cur.execute('SELECT COALESCE(MAX("id"), 0) + 1 FROM "_clasiffier"')
            next_id = cur.fetchone()[0]

            rows_to_insert = []
            for code, desc in FUNCTION_IN_ENUM:
                rows_to_insert.append((
                    next_id,
                    "function_zone",
                    "Функціональне призначення території",
                    code,
                    f"{code} - {desc}",
                ))
                next_id += 1

            for code, _ in FUNCTION_IN_ENUM:
                rows_to_insert.append((
                    next_id,
                    "function_zone_code",
                    "Код функціонального призначення території",
                    code,
                    code,
                ))
                next_id += 1

            for code, desc in FUNCTION_IN_ENUM:
                class_code = "100" + code.replace(".", "0")
                rows_to_insert.append((
                    next_id,
                    "function_zone_class",
                    "Класифікаційний код",
                    class_code,
                    f"{class_code} - {desc}",
                ))
                next_id += 1

            cur.executemany(
                'INSERT INTO "_clasiffier" ("id", "name_eng", "name_ukr", "code", "value") '
                "VALUES (?, ?, ?, ?, ?)",
                rows_to_insert,
            )
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 3. ЗАСТОСУВАННЯ ТА АДАПТАЦІЯ ІНДИВІДУАЛЬНИХ СТИЛІВ QML
# ---------------------------------------------------------------------------
def rebind_value_relations_in_qml(qml_text, classifier_id, classifier_source,
                                  field_names=None):
    """Підставляє актуальний ID та шлях до таблиці _clasiffier у ValueRelation віджети."""
    root = ET.fromstring(qml_text)
    for fc in root.findall(".//fieldConfiguration/field"):
        ew = fc.find("editWidget")
        if ew is not None and ew.get("type") == "ValueRelation":
            for opt in ew.findall(".//config/Option/Option"):
                oname = opt.get("name")
                if oname == "Layer":
                    opt.set("value", classifier_id)
                elif oname == "LayerName":
                    opt.set("value", "_clasiffier")
                elif oname == "LayerSource":
                    opt.set("value", classifier_source)
    if field_names is not None:
        indexes = {name: index for index, name in enumerate(field_names)}
        for field in root.findall(".//attributeEditorField"):
            if field.get("name") in indexes:
                field.set("index", str(indexes[field.get("name")]))
    return ET.tostring(root, encoding="unicode", xml_declaration=True)


def clear_existing_layer_styles(gpkg_path, table_names):
    """Скидає старі типові стилі в layer_styles, щоб уникнути конфліктів при збереженні."""
    conn = connect_gpkg(gpkg_path)
    try:
        cur = conn.cursor()
        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='layer_styles'")
        if cur.fetchone() is None:
            return
        for tbl in table_names:
            cur.execute(
                "DELETE FROM layer_styles WHERE f_table_name = ? AND styleName = ?",
                (tbl, tbl),
            )
            cur.execute(
                "UPDATE layer_styles SET useAsDefault = 0 WHERE f_table_name = ?",
                (tbl,),
            )
        conn.commit()
    finally:
        conn.close()


def apply_qml_style(vlayer, style_name, bound_qml):
    """Імпортує QML-стиль напряму через QDomDocument без звернення до layer_styles."""
    doc = QDomDocument()
    ok_xml, err_msg, err_line, err_col = doc.setContent(bound_qml)
    if not ok_xml:
        raise RuntimeError(f"Помилка розбору QML для {style_name} (рядок {err_line}, ст. {err_col}): {err_msg}")

    # importNamedStyle читає XML безпосередньо та самостійно емітить styleChanged
    ok_imp, imp_err = vlayer.importNamedStyle(doc)
    if not ok_imp:
        raise RuntimeError(f"Не вдалося застосувати стиль для {style_name}: {imp_err}")

    vlayer.triggerRepaint()
    if iface is not None and iface.layerTreeView() is not None:
        iface.layerTreeView().refreshLayerSymbology(vlayer.id())


def save_layer_style_to_db(vlayer, style_name):
    """Зберігає поточний стиль шару як типовий у таблиці layer_styles GeoPackage."""
    desc = f"Стиль {style_name} (ПКМУ 1557)"
    if hasattr(vlayer, "saveStyleToDatabaseV2"):
        _, db_err = vlayer.saveStyleToDatabaseV2(style_name, desc, True, "")
    else:
        db_err = vlayer.saveStyleToDatabase(style_name, desc, True, "")
    if db_err:
        raise RuntimeError(f"Не вдалося зберегти стиль {style_name} у GeoPackage: {db_err}")


def apply_and_save_qml_style(vlayer, style_name, bound_qml, save_to_db=True):
    """Імпортує QML-стиль напряму через QDomDocument та зберігає його в layer_styles."""
    apply_qml_style(vlayer, style_name, bound_qml)
    if save_to_db:
        save_layer_style_to_db(vlayer, style_name)


# ---------------------------------------------------------------------------
# 4. ОНОВЛЕННЯ ПРОЄКТУ В ОСНОВНОМУ ПОТОЦІ
# ---------------------------------------------------------------------------

def layer_table_in_gpkg(layer, gpkg_path):
    if not isinstance(layer, QgsVectorLayer) or layer.providerType() != "ogr":
        return None
    parts = QgsProviderRegistry.instance().decodeUri("ogr", layer.source())
    path = parts.get("path", "")
    if not path or os.path.normcase(os.path.abspath(path)) != os.path.normcase(
        os.path.abspath(gpkg_path)
    ):
        return None
    return parts.get("layerName")


def move_layer_next_to(project, layer, anchor, after=True):
    root = project.layerTreeRoot()
    node = root.findLayer(layer.id())
    anchor_node = root.findLayer(anchor.id())
    if node is None or anchor_node is None or node is anchor_node:
        return
    parent = anchor_node.parent()
    clone = node.clone()
    index = list(parent.children()).index(anchor_node) + int(after)
    # Під час видалення вузла міст реєстру має бачити інше посилання на шар.
    parent.insertChildNode(index, clone)
    node.parent().removeChildNode(node)


def build_project_update_steps(project, gpkg_path, qml_styles, old_styles,
                               create_backups=False, prebound_qml=None,
                               prebound_classifier=None):
    """Формує послідовність коротких неблокуючих кроків оновлення шарів і стилів проєкту."""
    target_tables = set(LAYER_ALIASES) | {"_clasiffier"}
    if create_backups:
        target_tables |= {"function_zoning_in_old", "function_zoning_pr_old"}

    existing_layers = []
    existing_tables = set()
    for layer in list(project.mapLayers().values()):
        table = layer_table_in_gpkg(layer, gpkg_path)
        if table in target_tables:
            existing_layers.append((table, layer))
            existing_tables.add(table)

    state = {"loaded": {}, "affected": []}
    steps = []
    root = project.layerTreeRoot()

    for table, layer in existing_layers:
        if table == "_clasiffier":
            def reload_classifier(layer=layer, table=table):
                provider = layer.dataProvider()
                if provider is not None:
                    provider.reloadData()
                layer.reload()
                if not layer.isValid():
                    layer.setDataSource(
                        f"{gpkg_path}|layername={table}", layer.name(), "ogr",
                    )
                if not layer.isValid():
                    raise RuntimeError(f"Не вдалося перепідключити шар {table}")
                state["loaded"].setdefault(table, []).append(layer)

            steps.append(("Оновлення довідника _clasiffier у проєкті…", reload_classifier))
        else:
            def reconnect_layer(layer=layer, table=table):
                layer.setDataSource(
                    f"{gpkg_path}|layername={table}", layer.name(), "ogr",
                )
                if not layer.isValid():
                    raise RuntimeError(f"Не вдалося перепідключити шар {table}")
                state["loaded"].setdefault(table, []).append(layer)

            steps.append((f"Перепідключення шару «{layer.name()}»…", reconnect_layer))

    for table in sorted(target_tables - existing_tables):
        display_name = LAYER_ALIASES.get(table, table)

        def add_missing_layer(table=table):
            layer = open_gpkg_layer(gpkg_path, table)
            if not layer.isValid():
                raise RuntimeError(f"Не вдалося відкрити шар {table}")
            project.addMapLayer(layer, False)
            root.addLayer(layer)
            if table == "_clasiffier":
                node = root.findLayer(layer.id())
                if node is not None:
                    node.setItemVisibilityChecked(False)
            state["loaded"][table] = [layer]

        steps.append((f"Додавання шару «{display_name}» у проєкт…", add_missing_layer))

    for table, alias in LAYER_ALIASES.items():
        def apply_style_step(table=table, alias=alias):
            classifier = state["loaded"]["_clasiffier"][0]
            classifier_info = (classifier.id(), classifier.source())
            expected_fields = expected_layer_field_names(table)
            for layer in state["loaded"][table]:
                layer.setName(alias)
                if (
                    prebound_qml is not None
                    and table in prebound_qml
                    and prebound_classifier == classifier_info
                    and list(layer.fields().names()) == expected_fields
                ):
                    bound_qml = prebound_qml[table]
                else:
                    bound_qml = rebind_value_relations_in_qml(
                        qml_styles[table], classifier.id(), classifier.source(),
                        layer.fields().names(),
                    )
                apply_qml_style(layer, table, bound_qml)
                state["affected"].append(layer)

        def save_style_step(table=table):
            save_layer_style_to_db(state["loaded"][table][0], table)

        steps.append((f"Застосування стилю для «{alias}»…", apply_style_step))
        steps.append((f"Збереження стилю «{alias}» у GeoPackage…", save_style_step))

    def finalize_project_step():
        loaded = state["loaded"]
        if create_backups:
            for table in ("function_zoning_in", "function_zoning_pr"):
                anchor = loaded[table][0]
                previous = anchor
                for layer in loaded[table + "_old"]:
                    layer.setName(LAYER_ALIASES[table] + " (old)")
                    if table in old_styles:
                        old_styles[table].writeToLayer(layer)
                    move_layer_next_to(project, layer, previous)
                    previous = layer
                    state["affected"].append(layer)
            previous = loaded["function_zoning_pr_old"][-1]
        else:
            previous = loaded["function_zoning_pr"][-1]

        for layer in loaded["function_zones"]:
            move_layer_next_to(project, layer, previous)
            previous = layer
        project.setDirty(True)

    steps.append(("Упорядкування шарів у дереві проєкту…", finalize_project_step))
    return steps, state


def update_project_layers(project, gpkg_path, qml_styles, old_styles,
                          create_backups=False):
    """Перепідключає шари, зберігаючи їхні ID та місце в дереві."""
    clear_existing_layer_styles(gpkg_path, list(LAYER_ALIASES))
    steps, state = build_project_update_steps(
        project, gpkg_path, qml_styles, old_styles,
        create_backups=create_backups,
    )
    for _, step_fn in steps:
        step_fn()
    return state["affected"]


def select_result_layers(layers):
    view = iface.layerTreeView()
    if view is None or not view.isVisible():
        return
    model = view.layerTreeModel()
    selection = view.selectionModel()
    if selection is None:
        return
    flags = getattr(QItemSelectionModel, "SelectionFlag", QItemSelectionModel)
    selection.clearSelection()
    first_index = None
    for layer in layers:
        node = model.rootGroup().findLayer(layer.id())
        if node is None:
            continue
        parent = node.parent()
        while parent is not None and parent is not model.rootGroup():
            parent.setExpanded(True)
            parent = parent.parent()
        if hasattr(view, "node2index"):
            index = view.node2index(node)
        else:
            index = model.node2index(node)
        if index.isValid():
            selection.select(index, flags.Select | flags.Rows)
            if first_index is None:
                first_index = index
    if first_index is not None:
        selection.setCurrentIndex(first_index, flags.NoUpdate)
        view.scrollTo(first_index)


# ---------------------------------------------------------------------------
# 5. ФОНОВА ЗАДАЧА ТА ДІАЛОГ
# ---------------------------------------------------------------------------

class GpkgPatchTask(QgsTask):
    stage_changed = pyqtSignal(str)

    def __init__(self, gpkg_path, style_paths, on_finished, create_backups=False,
                 convert_to_multi=True, classifier_info=None):
        flags = QgsTask.Flags() if hasattr(QgsTask, "Flags") else QgsTask.Flag(0)
        super().__init__("Оновлення функціонального зонування БГД", flags)
        self.gpkg_path = gpkg_path
        self.style_paths = style_paths
        self.create_backups = create_backups
        self.convert_to_multi = convert_to_multi
        self.classifier_info = classifier_info
        self.on_finished = on_finished
        self.qml_styles = {}
        self.bound_qml_styles = {}
        self.error = ""

    def run(self):
        backup_suffix = "_old" if self.create_backups else "__patch_tmp"
        preserve_fz = False
        try:
            self.stage_changed.emit("Перевірка файлів стилів QML…")
            for table, style_path in self.style_paths.items():
                qml = Path(style_path).read_text(encoding="utf-8")
                if self.classifier_info is not None:
                    classifier_id, classifier_source = self.classifier_info
                    self.bound_qml_styles[table] = rebind_value_relations_in_qml(
                        qml, classifier_id, classifier_source,
                        expected_layer_field_names(table),
                    )
                else:
                    ET.fromstring(qml)
                self.qml_styles[table] = qml

            preserve_fz = should_migrate_existing_function_zones(self.gpkg_path)
            fallback_koatuu = resolve_fallback_koatuu(self.gpkg_path)
            self.stage_changed.emit(
                "Створення копій старих шарів…"
                if self.create_backups
                else "Підготовка даних для міграції…"
            )
            for index, table in enumerate(
                ("function_zoning_in", "function_zoning_pr")):
                duplicate_layer_in_gpkg(
                    self.gpkg_path, table, table + backup_suffix,
                )
                self.setProgress((index + 1) * 15)
            if preserve_fz:
                duplicate_layer_in_gpkg(
                    self.gpkg_path, "function_zones", "function_zones__patch_tmp",
                )
            self.stage_changed.emit("Оновлення структури та перенесення об’єктів…")
            patch_gpkg_tables_and_metadata(
                self.gpkg_path,
                progress_callback=lambda fraction: self.setProgress(
                    30 + fraction * 55
                ),
                backup_suffix=backup_suffix,
                preserve_existing_fz=preserve_fz,
                fallback_koatuu=fallback_koatuu,
                convert_to_multi=self.convert_to_multi,
            )
            if preserve_fz:
                remove_gpkg_layer(self.gpkg_path, "function_zones__patch_tmp")
            if not self.create_backups:
                for table in ("function_zoning_in", "function_zoning_pr"):
                    remove_gpkg_layer(self.gpkg_path, table + backup_suffix)
            self.stage_changed.emit("Оновлення довідника _clasiffier…")
            patch_clasiffiers_in_gpkg(self.gpkg_path)
            clear_existing_layer_styles(self.gpkg_path, list(LAYER_ALIASES))
            self.setProgress(100)
            return True
        except Exception as error:
            self.error = str(error)
            return False

    def finished(self, result):
        self.on_finished(result, self.error)


class GpkgPatchDialog(QDialog):
    def __init__(self, gpkg_list, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Оновлення функціонального зонування БГД (v1.1)")
        self.setMinimumWidth(600)
        self.task = None
        self.running = False
        self.create_backups = False
        self.convert_to_multi = True
        self._ui_steps = []
        self._ui_state = None
        self._ui_step_index = 0

        layout = QVBoxLayout(self)
        description = QLabel(
            "Патч оновлює функціональне зонування БГД з v1.0 до перехідної v1.1 "
            "за п. 2 наказу Мінрозвитку № 1776 (ПКМУ № 1557):\n"
            "• оновлює структуру шарів і переносить об’єкти;\n"
            "• створює шар «Функціональні зони» та переносить до нього об’єкти з проєктного шару;\n"
            "• оновлює довідник _clasiffier, форми та стилі;\n"
            "• за вибором створює копії старих шарів;\n"
            "• за вибором застосовує тип MultiPolygon до нових шарів;\n"
        )
        description.setWordWrap(True)
        layout.addWidget(description)
        warning = QLabel(
            "<b>Увага!</b> Скрипт змінює обрану БГД: \nПеред запуском рекомендуємо скопіювати базу GeoPackage і проєкт QGIS."
        )
        warning.setWordWrap(True)
        layout.addWidget(warning)
        layout.addWidget(QLabel(
            "Оберіть файл БГД у форматі GeoPackage з поточного проєкту для оновлення:"
        ))
        self.combo = QComboBox()
        for path in gpkg_list:
            self.combo.addItem(f"{os.path.basename(path)} — ({path})", path)
        layout.addWidget(self.combo)

        self.chk_multipolygon = QCheckBox(
            "Перетворити геометрію шарів функціональних зон на MultiPolygon/MultiPolygonZ (необов’язково)"
        )
        self.chk_multipolygon.setChecked(False)
        layout.addWidget(self.chk_multipolygon)

        self.chk_backups = QCheckBox(
            "Створити копії старих шарів в БГД та додати їх у поточнийпроєкт"
        )
        self.chk_backups.setChecked(False)
        layout.addWidget(self.chk_backups)

        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.status.hide()
        layout.addWidget(self.status)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.hide()
        layout.addWidget(self.progress)

        buttons = QHBoxLayout()
        buttons.addStretch()
        self.btn_run = QPushButton("Оновити")
        self.btn_run.clicked.connect(self.start_patch)
        buttons.addWidget(self.btn_run)
        self.btn_cancel = QPushButton("Скасувати")
        self.btn_cancel.clicked.connect(self.reject)
        buttons.addWidget(self.btn_cancel)
        layout.addLayout(buttons)

    def selected_gpkg(self):
        return self.combo.currentData()

    def set_busy(self, busy):
        self.running = busy
        self.combo.setEnabled(not busy)
        self.chk_multipolygon.setEnabled(not busy)
        self.chk_backups.setEnabled(not busy)
        self.btn_run.setEnabled(not busy)
        self.btn_cancel.setEnabled(not busy)
        self.status.setVisible(busy)
        self.progress.setVisible(busy)

    def reject(self):
        if not self.running:
            super().reject()

    def closeEvent(self, event):
        if self.running:
            event.ignore()
        else:
            super().closeEvent(event)

    def start_patch(self):
        if self.running:
            return
        target_gpkg = self.selected_gpkg()
        project = QgsProject.instance()
        self.convert_to_multi = self.chk_multipolygon.isChecked()
        self.create_backups = self.chk_backups.isChecked()
        try:
            for layer in project.mapLayers().values():
                if (
                    layer_table_in_gpkg(layer, target_gpkg) is not None
                    and layer.isEditable()
                ):
                    raise RuntimeError(
                        f"Шар «{layer.name()}» перебуває в режимі редагування. "
                        "Збережіть або скасуйте зміни перед запуском."
                    )
            assets_dir = resolve_assets_dir(target_gpkg)
            style_paths = {}
            for table in LAYER_ALIASES:
                style_path = assets_dir / f"{table}.qml"
                if not style_path.is_file():
                    raise FileNotFoundError(f"Не знайдено файл стилю: {style_path}")
                style_paths[table] = style_path

            classifier_info = None
            for layer in project.mapLayers().values():
                if layer_table_in_gpkg(layer, target_gpkg) == "_clasiffier":
                    classifier_info = (layer.id(), layer.source())
                    break

            self.old_styles = {}
            if self.create_backups:
                for layer in project.mapLayers().values():
                    table = layer_table_in_gpkg(layer, target_gpkg)
                    if table in ("function_zoning_in", "function_zoning_pr"):
                        style = QgsMapLayerStyle()
                        style.readFromLayer(layer)
                        self.old_styles.setdefault(table, style)
        except Exception as error:
            QMessageBox.critical(self, "Не вдалося почати оновлення", str(error))
            return

        self.project = project
        self.target_gpkg = target_gpkg
        self.canvas = iface.mapCanvas()
        self.was_frozen = self.canvas.isFrozen()
        self.canvas.stopRendering()
        self.canvas.freeze(True)
        self.set_busy(True)
        self.status.setText("Підготовка фонової задачі…")
        try:
            self.task = GpkgPatchTask(
                target_gpkg, style_paths, self.patch_finished,
                create_backups=self.create_backups,
                convert_to_multi=self.convert_to_multi,
                classifier_info=classifier_info,
            )
            self.task.stage_changed.connect(self.status.setText)
            QgsApplication.taskManager().addTask(self.task)
        except Exception as error:
            self.canvas.freeze(self.was_frozen)
            self.set_busy(False)
            QMessageBox.critical(self, "Не вдалося почати оновлення", str(error))

    def patch_finished(self, success, error):
        task = self.task
        self.task = None
        if not success:
            target_tables = set(LAYER_ALIASES) | {
                "_clasiffier",
                "function_zoning_in_old",
                "function_zoning_pr_old",
            }
            # Providers may still cache the schema preceding a failed task.
            for layer in self.project.mapLayers().values():
                if layer_table_in_gpkg(layer, self.target_gpkg) in target_tables:
                    layer.reload()
            self._finish_ui_update(False, error or "Фонове оновлення не завершено.")
            return

        try:
            self._ui_steps, self._ui_state = build_project_update_steps(
                self.project,
                self.target_gpkg,
                task.qml_styles,
                self.old_styles,
                create_backups=self.create_backups,
                prebound_qml=task.bound_qml_styles,
                prebound_classifier=task.classifier_info,
            )
            self._ui_step_index = 0
        except Exception as exception:
            self._finish_ui_update(False, str(exception))
            return

        if not self._ui_steps:
            self._finish_ui_update(True, "")
            return

        self.status.setText(self._ui_steps[0][0])
        QTimer.singleShot(0, self._run_next_ui_step)

    def _run_next_ui_step(self):
        if self._ui_step_index >= len(self._ui_steps):
            self._finish_ui_update(True, "")
            return

        step_fn = self._ui_steps[self._ui_step_index][1]
        self._ui_step_index += 1
        try:
            step_fn()
        except Exception as exception:
            self._finish_ui_update(False, str(exception))
            return

        if self._ui_step_index < len(self._ui_steps):
            self.status.setText(self._ui_steps[self._ui_step_index][0])
        QTimer.singleShot(0, self._run_next_ui_step)

    def _finish_ui_update(self, success, error):
        affected = self._ui_state["affected"] if (success and self._ui_state) else []
        self._ui_steps = []
        self._ui_state = None
        self._ui_step_index = 0

        self.canvas.freeze(self.was_frozen)
        if not self.was_frozen:
            self.canvas.refresh()
        self.set_busy(False)

        if not success:
            QMessageBox.critical(self, "Помилка під час оновлення", error)
            return

        self.accept()
        select_result_layers(affected)
        backup_line = (
            "• Збережено старі шари з суфіксом _old та розміщено поруч у проєкті.\n"
            if self.create_backups
            else ""
        )
        QMessageBox.information(
            iface.mainWindow(), "Готово",
            f"GeoPackage успішно оновлено:\n{self.target_gpkg}\n\n"
            f"{backup_line}"
            "• Оновлено структуру та домени шарів (перехідна версія v1.1).\n"
            "• Створено шар «Функціональні зони» та перенесено об’єкти з проєктного шару.\n"
            "• Оновлено _clasiffier, форми та стилі.\n\n"
            "Збережіть проєкт QGIS, щоб записати зміни його налаштувань.",
        )


def run_patcher():
    global _patch_dialog
    previous = globals().get("_patch_dialog")
    if previous is not None and previous.isVisible():
        previous.raise_()
        previous.activateWindow()
        return
    gpkg_files = find_matching_gpkgs_in_project()
    if not gpkg_files:
        QMessageBox.warning(
            iface.mainWindow(), "Файли не знайдено",
            "У поточному проєкті не знайдено GeoPackage з таблицями:\n"
            "• _clasiffier\n• function_zoning_in\n• function_zoning_pr",
        )
        return
    _patch_dialog = GpkgPatchDialog(gpkg_files, iface.mainWindow())
    modality = getattr(Qt, "WindowModality", Qt)
    _patch_dialog.setWindowModality(modality.WindowModal)
    _patch_dialog.show()


run_patcher()
