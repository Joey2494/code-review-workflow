def add_item(item, items=None):
    """Append an item and return a list."""
    if items is None:
        items = []
    items.append(item)
    return items
