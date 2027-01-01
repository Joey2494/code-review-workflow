"""Teaching example: deliberately raise and handle ZeroDivisionError."""


def demonstrate():
    try:
        return 1 / 0
    except ZeroDivisionError:
        return 0
