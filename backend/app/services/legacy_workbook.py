"""Read legacy Excel values and merged ranges for the schedule parsers."""

import struct
from typing import BinaryIO

import xlrd
from openpyxl import Workbook
from xlrd.compdoc import CompDocError


MAX_ROWS = 20000
MAX_COLUMNS = 200
MAX_RANGE_CELLS = 400000


def _value(cell, datemode: int):
    if cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
        return None
    if cell.ctype == xlrd.XL_CELL_DATE:
        try:
            value = xlrd.xldate_as_datetime(cell.value, datemode)
        except (OverflowError, ValueError) as exc:
            raise ValueError("Недопустимая дата или время в XLS") from exc
        return value.time() if 0 <= cell.value < 1 else value
    if cell.ctype == xlrd.XL_CELL_BOOLEAN:
        return bool(cell.value)
    if (
        cell.ctype == xlrd.XL_CELL_NUMBER
        and isinstance(cell.value, float)
        and cell.value.is_integer()
    ):
        return int(cell.value)
    if cell.ctype == xlrd.XL_CELL_ERROR:
        return xlrd.error_text_from_code.get(cell.value)
    return cell.value


def load_xls(stream: BinaryIO) -> Workbook:
    stream.seek(0)
    try:
        book = xlrd.open_workbook(
            file_contents=stream.read(),
            formatting_info=True,
            on_demand=True,
            ragged_rows=True,
        )
    except (xlrd.XLRDError, CompDocError, struct.error, IndexError, ValueError) as exc:
        raise ValueError("Повреждённая или неподдерживаемая книга XLS") from exc

    try:
        if not 1 <= book.nsheets <= 1000:
            raise ValueError("Недопустимое количество листов XLS")

        workbook = Workbook()
        workbook.remove(workbook.active)
        declared_cells = 0
        for index in range(book.nsheets):
            try:
                sheet = book.sheet_by_index(index)
            except (xlrd.XLRDError, struct.error, IndexError, ValueError) as exc:
                raise ValueError("Повреждённый лист XLS") from exc
            if sheet.nrows > MAX_ROWS or sheet.ncols > MAX_COLUMNS:
                raise ValueError("Недопустимый диапазон XLS")
            rows, columns = sheet.nrows, sheet.ncols
            for top, bottom, left, right in sheet.merged_cells:
                if not (
                    0 <= top < bottom <= MAX_ROWS and 0 <= left < right <= MAX_COLUMNS
                ):
                    raise ValueError("Недопустимое объединение ячеек XLS")
                rows, columns = max(rows, bottom), max(columns, right)
                declared_cells += (bottom - top) * (right - left)
            declared_cells += rows * columns
            if declared_cells > MAX_RANGE_CELLS:
                raise ValueError("Превышен лимит диапазонов XLS")

            target = workbook.create_sheet(sheet.name)
            for row in range(sheet.nrows):
                for col, cell in enumerate(sheet.row(row), 1):
                    value = _value(cell, book.datemode)
                    if value is not None:
                        result = target.cell(row + 1, col, value)
                        if cell.ctype == xlrd.XL_CELL_TEXT:
                            result.data_type = "s"
            for top, bottom, left, right in sheet.merged_cells:
                target.merge_cells(
                    start_row=top + 1,
                    end_row=bottom,
                    start_column=left + 1,
                    end_column=right,
                )
            book.unload_sheet(index)
        return workbook
    finally:
        book.release_resources()
