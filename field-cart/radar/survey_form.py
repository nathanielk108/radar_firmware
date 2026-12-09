"""Record tape measurements on an existing, unchanged antenna mount."""
import math
from tkinter import messagebox

def _vector(text, parse):
    if not text.strip():
        return None
    parts=text.split(',')
    if len(parts)!=3:
        raise ValueError('Give three comma-separated distances in right, forward, up order. Use ? for an unknown distance.')
    return [None if item.strip() in ('','?') else parse(item) for item in parts]


def open_survey(app, form, parse):
    from .mount_survey import save_survey
    app.idle()
    labels=['IMU board center · right, forward, up','Horn opening center · right, forward, up',
            'RX center spacing','Estimated tape uncertainty (optional)','Mount orientation / landmarks']
    fields=[(label,'') for label in labels]
    reply=form(app.root,'Survey antenna mount',fields,
        'Keep the mount fixed. Measure from the midpoint between the receiver centers. '
        'For each landmark enter three signed distances, e.g. 0 in, -8 in, 2 in. '
        'Left, back and down are negative. Use ? for an unknown axis. '
        'Use Layout & channels if the hardware itself moved.')
    if not reply:
        return
    board,horn,spacing,sigma,notes=(reply[k] for k in labels)
    board,horn=_vector(board,parse),_vector(horn,parse)
    spacing=parse(spacing) if spacing else None
    if all(x is None for x in (board,horn,spacing)):
        raise ValueError('Enter at least one measured landmark or the receiver spacing.')
    uncertainties={}
    if sigma:
        value=parse(sigma)
        if not math.isfinite(value) or value<=0:
            raise ValueError('Enter a positive uncertainty or leave it blank.')
        for key, measured in [('imu_board_center_m',board),('horn_opening_m',horn),('rx_spacing_m',spacing)]:
            if measured is not None:
                uncertainties[key]=value
    save_survey(app.layout,imu_board_center_m=board,horn_opening_m=horn,rx_spacing_m=spacing,
                uncertainty_m=uncertainties,notes=notes,source='Operator tape survey in Field Cart')
    app.note('Mount survey saved for '+app.layout['id'])
    messagebox.showinfo('Antenna mount','Saved for new recordings on this unchanged cart. The original calibration records are preserved.',parent=app.root)
