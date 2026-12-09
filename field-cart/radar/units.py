"""Operator measurements use feet and whole inches. Stored geometry uses SI."""
import math


def length(meters):
    inches=int(math.floor(abs(float(meters))/.0254+.5))
    feet,remainder=divmod(inches,12)
    sign="−" if meters<0 and inches else ""
    if feet and remainder:return f"{sign}{feet} ft {remainder} in"
    return f"{sign}{feet} ft" if feet else f"{sign}{remainder} in"


def brief(meters):
    return length(meters).replace(" ft ","′").replace(" ft","′").replace(" in","″")
