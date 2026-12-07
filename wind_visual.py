"""Screen-space geographic wind glyphs, shared by route and windgram.

Fixed-length arrows encode horizontal flow direction only, with north up.
The number and explicit discrete colour scale encode speed in m/s.
"""
from __future__ import annotations

import math

import numpy as np

WIND_VISUAL_VERSION = "screen_vector_v2"
WIND_BOUNDS = (0, 5, 10, 15, 20, 30, 60)
WIND_COLORS = ("#EFF6FB", "#D5E9F6", "#ABD4ED", "#75B7DE", "#F7CE8D", "#F1AAA5")
WIND_LABELS = ("<5", "5–10", "10–15", "15–20", "20–30", "≥30")
WIND_INK = "#19394F"
UNKNOWN_COLOR = "#DCE3E8"
GLYPH_W_PT = 60.0
GLYPH_H_PT = 22.0
ARROW_LENGTH_PT = 23.0


def finite_number(value):
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError, OverflowError):
        return False


def wind_state(speed, direction):
    if not finite_number(speed) or float(speed) < 0:
        return "unknown_speed"
    if float(speed) == 0:
        return "calm"
    if not finite_number(direction) or not 0 <= float(direction) <= 360:
        return "unknown_direction"
    return "vector"


def wind_flow_unit(direction):
    """dd FROM, clockwise from true north -> (east,north) screen vector TO."""
    radians = math.radians((float(direction) + 180) % 360)
    return math.sin(radians), math.cos(radians)


def wind_speed_label(speed):
    if not finite_number(speed) or float(speed) < 0:
        return "—"
    v = float(speed)
    if v == 0:
        return "0"
    if v < .1:
        return "<0.1"
    if v < 1:
        return f"{v:.1f}"
    return f"{v:.0f}"


def wind_from_label(speed, direction):
    state = wind_state(speed, direction)
    if state == "calm":
        return "штиль"
    if state != "vector":
        return "—"
    return f"{int(round(float(direction))) % 360 or 360:03d}°"


def wind_speed_color(speed):
    if not finite_number(speed) or float(speed) < 0:
        return UNKNOWN_COLOR
    return WIND_COLORS[int(np.searchsorted(WIND_BOUNDS[1:-1], float(speed), side="right"))]


def wind_palette():
    from matplotlib.colors import BoundaryNorm, ListedColormap
    cmap = ListedColormap(WIND_COLORS, name="gfs_wind_mobile")
    cmap.set_bad(UNKNOWN_COLOR)
    cmap.set_over(WIND_COLORS[-1])
    return cmap, BoundaryNorm(WIND_BOUNDS, cmap.N, clip=True)


def relative_luminance(color):
    from matplotlib.colors import to_rgb
    rgb = to_rgb(color)
    linear = [c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4 for c in rgb]
    return sum(a*b for a,b in zip(linear, (.2126,.7152,.0722)))


def contrast_ratio(a,b):
    lo,hi=sorted((relative_luminance(a),relative_luminance(b)))
    return (hi+.05)/(lo+.05)


def contrasting_ink(background):
    return WIND_INK if contrast_ratio(WIND_INK,background)>=4.5 else "#FFFFFF" if contrast_ratio("#FFFFFF",background)>=4.5 else "#000000"


def direction_polygon(direction, length=ARROW_LENGTH_PT, center=(0.,0.)):
    """Filled arrow, in points. Tip location does not depend on data aspect."""
    dx,dy=wind_flow_unit(direction)
    shape=np.array([[-.5,-.08],[.08,-.08],[.08,-.24],[.5,0],[.08,.24],[.08,.08],[-.5,.08]])*length
    return shape @ np.array([[dx,-dy],[dy,dx]]).T + np.asarray(center)


def _draw_symbol(box,speed,direction,cx,cy,length,color):
    from matplotlib.patches import Polygon,Circle
    from matplotlib.text import Text
    state=wind_state(speed,direction)
    if state=="vector":
        box.add_artist(Polygon(direction_polygon(direction,length,(cx,cy)),fc=color,ec=color,lw=.3))
    elif state=="calm":
        box.add_artist(Circle((cx,cy),length*.22,fill=False,ec=color,lw=1.9))
    else:
        box.add_artist(Text(cx,cy,"?" if state=="unknown_direction" else "—",ha="center",va="center",
                            fontsize=max(10.,length*.70),color=color,weight="bold"))


def _add_box(ax,box,xy,xybox=None,zorder=5):
    from matplotlib.offsetbox import AnnotationBbox
    artist=AnnotationBbox(box,xy,xybox=xy if xybox is None else xybox,xycoords="data",
                         boxcoords="data",box_alignment=(.5,.5),frameon=False,pad=0,
                         annotation_clip=True,zorder=zorder)
    ax.add_artist(artist)
    return artist


def add_direction_symbol(ax,x,y,speed,direction,*,size=16.,color=WIND_INK):
    """Direction-only symbol for uniform pressure cells (also inverted y axes)."""
    from matplotlib.offsetbox import DrawingArea
    box=DrawingArea(size+2,size+2,0,0)
    _draw_symbol(box,speed,direction,(size+2)/2,(size+2)/2,size,color)
    return _add_box(ax,box,(x,y))


def add_wind_glyph(ax,x,z,speed,direction,*,pro=False,label_z=None):
    """Native marker stays at z; near boundaries label_z can move inward."""
    from matplotlib.offsetbox import DrawingArea
    from matplotlib.text import Text
    box=DrawingArea(GLYPH_W_PT,GLYPH_H_PT,0,0)
    _draw_symbol(box,speed,direction,13.,GLYPH_H_PT/2,ARROW_LENGTH_PT,WIND_INK)
    label=wind_speed_label(speed)
    box.add_artist(Text(40.,14. if pro else 11.,label,ha="center",va="center",
                        fontsize=12.4 if len(label)>3 else 14.4 if pro else 15.5,
                        weight="bold",color=WIND_INK))
    if pro:
        box.add_artist(Text(40.,4.3,wind_from_label(speed,direction),ha="center",va="center",
                            fontsize=9.8,color=WIND_INK))
    return _add_box(ax,box,(x,z),None if label_z is None else (x,label_z))


def draw_wind_scale(ax, *, start=.43, end=1., bottom=1.018, height=.027, label_y=1.053):
    """Speed breakpoints in a compact strip; avoid adjacent range labels."""
    from matplotlib.patches import Rectangle
    step=(end-start)/len(WIND_COLORS)
    for i,color in enumerate(WIND_COLORS):
        x=start+i*step
        ax.add_patch(Rectangle((x,bottom),step-.004,height,transform=ax.transAxes,
                               fc=color,ec="#7895A6",lw=.4,clip_on=False,zorder=5))
    for i,bound in enumerate(WIND_BOUNDS[:-1]):
        ax.text(start+i*step,label_y,f"{bound}"+("+" if i==len(WIND_COLORS)-1 else ""),
                ha="center",va="bottom",fontsize=10.3,color=WIND_INK,
                transform=ax.transAxes,clip_on=False)
