def plain_markdown(value: str) -> str:
    for item in ("\\", "`", "*", "_", "{", "}", "[", "]", "<", ">", "#", "|"):
        value = value.replace(item, "\\" + item)
    return value
