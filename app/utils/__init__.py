"""
app/utils

Вспомогательные функции и различные утилиты
"""
import re


async def is_mkb_codes_valid(mkb_codes_string: str) -> bool:
    """
    Проверить валидность введенной строки с кодами МКБ-10 при загрузке документа
    Формат МКБ-10: одна заглавная латинская буква и две цифры, например: "A00", "Z99" или с уточнением "A01.1"
    """
    mkb_list = re.split(r'[,;:]', mkb_codes_string.strip())
    return any(re.match(r"^[А-ЯA-Za-zа-я]\d{2,}(?:\.\d+)?$", mkb.strip()) for mkb in mkb_list)