"""Exercise the shipped replay pipeline. All output stays under the requested folder."""
import hashlib
from pathlib import Path
import time

import numpy as np

from . import engine, store


def replay_cone(app, source, destination):
    """Record the actual Tk cone after an ordinary replay and after its freshness timer expires."""
    from PIL import ImageTk
    from . import capture
    from .cone_view import cone_display
    from . import VERSION

    source, destination = Path(source), Path(destination)
    manifest = store.read(source / "manifest.json")
    if (manifest.get("synthetic") or manifest.get("purpose") != "live-wall-range" or
            manifest.get("state") != "closed" or not manifest.get("windows")):
        raise ValueError("A closed physical live recording is required")
    capture._ports = lambda: []
    root, view = app.root, app.range_view
    seen = []
    blocks = []
    original_push = view.push
    def observe(frame):
        original_push(frame)
        seq=frame.get("capture_sequence")
        seen.append((seq, frame.get("replay", False)))
        if isinstance(seq,int) and seq%16==0:
            blocks.append(dict(sequence=seq,range_ft=frame.get("display_range_ft"),
                models=frame.get("bearing_models",{}),decision=frame.get("live_cone_decision")))
    view.push = observe
    deadline = time.monotonic() + max(35,manifest["windows"]*2)
    def snapshot(label):
        root.update_idletasks()
        canvas = view.canvas
        if (app.nb.select() != str(view) or view.view.get() != "cone" or not canvas.winfo_ismapped()
                or view._image is None or canvas.itemcget(view._item, "image") != str(view._image)):
            raise ValueError("The actual replay cone canvas is not visible")
        image = ImageTk.getimage(view._image).convert("RGB")
        if image.tobytes() != view.render_image().convert("RGB").tobytes():
            raise ValueError("Tk pixels differ from the current cone")
        filename = destination.with_name(destination.stem + "-" + label + ".png")
        image.save(filename)
        return dict(display=cone_display(view.history), image=filename.name, size=list(image.size),
                    rgb_sha256=hashlib.sha256(image.tobytes()).hexdigest())
    def finish():
        try:
            if app.last_error: raise ValueError(app.last_error)
            if app.busy or not seen:
                if time.monotonic() >= deadline: raise TimeoutError("Saved replay did not complete")
                root.after(80, finish)
                return
            if (not all(replay for _,replay in seen) or len(seen)!=manifest["windows"]
                    or [seq for seq,_ in seen]!=list(range(1,len(seen)+1))):
                raise ValueError("Incomplete native replay sequence")
            current = snapshot("current")
            view._expire()
            stale = snapshot("stale")
            if stale["display"]["kind"] != "none":
                raise ValueError("The expired receiver display retained a marker")
            report = dict(status="complete",version=VERSION,session=source.name,mode="recorded calibration",
                          windows=len(seen),blocks=blocks,current=current,stale=stale)
        except Exception as error:
            report = dict(status="failed",session=source.name,reason=str(error))
        store.write(destination,report)
        root.after_idle(root.destroy)
    def start():
        try:
            app.start_live_range(replay_path=source)
        except Exception as error:
            store.write(destination,dict(status="failed",session=source.name,reason=str(error)))
            root.after_idle(root.destroy)
            return
        root.after(100,finish)
    root.after_idle(start)


def replay_gui(app,path,destination):
    """Replay the selected physical directory through the ordinary Tk handler.

    The test substitutes the chosen folder for the OS picker, then inspects the
    actual rendered result. It never calls an acquisition command.
    """
    import tkinter as tk
    from tkinter import filedialog,ttk
    root=app.root
    path=Path(path)
    # These automation paths exercise saved files and never need a USB status read.
    from . import capture
    capture._ports=lambda:[]
    if store.read(path/"manifest.json").get("purpose")=="live-wall-range":
        return _live_gui_controls(app,path,destination)
    deadline=time.monotonic()+35

    def finish(result):
        store.write(destination,result)
        root.after_idle(root.destroy)

    def widgets(widget):
        yield widget
        for child in widget.winfo_children():
            yield from widgets(child)

    def inspect():
        try:
            if app.last_error:raise ValueError(app.last_error)
            panels=[w for w in root.winfo_children() if isinstance(w,tk.Toplevel) and w.title()=="Parked wall measurement"]
            if not panels or app.busy:
                if time.monotonic()>deadline:raise TimeoutError("Parked result window did not complete")
                root.after(50,inspect)
                return
            root.update_idletasks()
            panel=panels[0]
            children=list(widgets(panel))
            labels=[w.cget("text") for w in children if isinstance(w,ttk.Label)]
            charts=[]
            for canvas in [w for w in children if isinstance(w,tk.Canvas)]:
                lines=[i for i in canvas.find_all() if canvas.type(i)=="line"]
                shapes={canvas.itemcget(i,"fill"):canvas.coords(i) for i in lines}
                zero=shapes["#8b9ca0"][1]
                def trace(color):
                    y=np.asarray(shapes[color][1::2])
                    return dict(points=len(y),above_zero=bool(np.any(y<zero)),below_zero=bool(np.any(y>zero)))
                charts.append(dict(mapped=bool(canvas.winfo_ismapped()),target_minus_empty=trace("#5ed6c9"),
                                   empty_repeat_minus_empty=trace("#8d9fa3")))
            if len(charts)!=2 or not all(chart["mapped"] and chart["target_minus_empty"]["points"]>2 and
                    chart["empty_repeat_minus_empty"]["points"]>2 for chart in charts):
                if time.monotonic()<deadline and len(charts)==2 and not all(c["mapped"] for c in charts):
                    root.after(100,inspect)
                    return
                raise ValueError(f"Expected two visible receiver charts: {charts}")
            finish(dict(status="complete",source_session=path.name,view=panel.title(),readout=labels[0],
                        receiver_labels=[s for s in labels if "Target minus empty" in s],charts=charts,
                        location_labels=[s for s in labels if "bearing unresolved" in s.lower() or "°" in s],
                        profile_sha256=hashlib.sha256((path/"calibration"/"parked-range.json").read_bytes()).hexdigest()))
        except Exception as error:
            finish(dict(status="failed",reason=str(error)))

    def open_selected():
        picker=filedialog.askdirectory
        try:
            filedialog.askdirectory=lambda **kwargs:str(path)
            app.open_recording()
        except Exception as error:
            finish(dict(status="failed",reason=str(error)))
            return
        finally:
            filedialog.askdirectory=picker
        root.after(50,inspect)

    root.after_idle(open_selected)


def _live_gui_controls(app,source,destination):
    """Drive the actual toolbar using the recording as the input to native replay."""
    root=app.root
    original_start=app.start_live_range
    app.start_live_range=lambda:original_start(replay_path=source)
    push=app.range_view.push
    frames=[]
    clicks=[]
    cone_checks=[]
    def cone_proof(stage):
        from PIL import ImageTk
        from .cone_view import render_cone
        view=app.range_view
        root.update_idletasks()
        canvas=view.canvas
        if (view.view.get()!='cone' or app.nb.select()!=str(view) or not canvas.winfo_ismapped()
                or view._image is None or canvas.type(view._item)!='image'
                or canvas.itemcget(view._item,'image')!=str(view._image)):
            raise ValueError(f'The default radar cone is not visible at {stage}')
        live=ImageTk.getimage(view._image).convert('RGB')
        expected=render_cone(view.history,(canvas.winfo_width(),canvas.winfo_height()))
        actual=hashlib.sha256(live.tobytes()).hexdigest()
        if live.size!=expected.size or actual!=hashlib.sha256(expected.tobytes()).hexdigest():
            raise ValueError(f'The displayed canvas differs from the cone view at {stage}')
        cone_checks.append(dict(stage=stage,mode=view.view.get(),pixels=list(live.size),pixel_sha256=actual))
    trial=store.read(source/"manifest.json")
    check_wall=trial.get("purpose")=="live-wall-range" and trial.get("windows",0)>=16
    def observed(frame):
        push(frame)
        frames.append(dict(estimate_ft=frame.get("estimate_ft"),used=frame.get("windows_used"),
                           replay=frame["replay"],rx_valid=frame["rx_valid"],sequence=frame["capture_sequence"],
                           bearing_supported=frame["bearing_supported"],target_forward_ft=frame["target_forward_ft"],
                           target_right_ft=frame["target_right_ft"],reason=frame.get("bearing_reason"),
                           experimental_wall_point=frame.get("experimental_wall_point"),
                           experimental_ready=frame.get("experimental_bearing_ready",False),
                           prediction_labels=app.range_view.history.frames[-1].get("predicted")))
    app.range_view.push=observed
    started=time.monotonic()
    def finish(**items):
        store.write(destination,dict(source_session=source.name,controls=clicks,frames=frames,cone_checks=cone_checks,**items))
        root.after_idle(root.destroy)
    def drive():
        try:
            if app.last_error:raise ValueError(app.last_error)
            if time.monotonic()-started>35:raise TimeoutError("Live controls did not finish")
            if not clicks:
                if app.nb.select()!=str(app.range_view):raise ValueError("Default tab differs from Live radar")
                if not app.range_view.canvas.winfo_ismapped() or app.range_view._image is None:
                    root.after(35,drive)
                    return
                cone_proof('Startup')
                clicks.append("Run");app.run_button.invoke()
            elif clicks[-1]=="Run" and frames:
                cone_proof('Run')
                app.pause_button.invoke()
                if not app.pause.is_set():raise ValueError("Pause event missing")
                clicks.append("Pause")
                root.after(220,drive)
                return
            elif clicks[-1]=="Pause":
                cone_proof('Pause')
                app.pause_button.invoke()
                if app.pause.is_set():raise ValueError("Resume event missing")
                clicks.append("Resume")
            elif clicks[-1]=="Resume" and any(f["experimental_ready"] if check_wall else f["estimate_ft"] is not None for f in frames):
                cone_proof('Resume')
                app.stop_button.invoke()
                if not app.cancel.is_set():raise ValueError("Stop event missing")
                clicks.append("Stop")
            elif clicks[-1]=="Stop" and not app.busy:
                cone_proof('Stop')
                if not all(f["replay"] and all(f["rx_valid"]) for f in frames):
                    raise ValueError("Recorded paired scope inputs unavailable")
                if not all(f["bearing_supported"] or (f["target_forward_ft"] is None and f["target_right_ft"] is None) for f in frames):
                    raise ValueError("Unqualified location displayed")
                finish(status="complete",run_enabled="disabled" not in app.run_button.state(),
                       input="Saved simultaneous scope recordings through the live replay reader")
                return
            root.after(35,drive)
        except Exception as exc:
            app.cancel.set()
            finish(status="failed",reason=str(exc))
    root.after_idle(drive)


def run_tests(destination):
    dest=Path(destination)
    dest.mkdir(parents=True,exist_ok=True)
    old=store.ROOT
    store.ROOT=dest/"test-data"
    try:
        p=engine.fixture()
        snapshots=[]
        before=time.perf_counter()
        clean,events=engine.replay(p,lambda s,e,r:snapshots.append(s))
        elapsed=time.perf_counter()-before
        repeat,_=engine.replay(p)
        assert len(events)==8 and clean["chirps"]==64
        assert np.array_equal(clean["power"],repeat["power"],equal_nan=True)
        assert np.isfinite(clean["power"]).any() and np.isnan(clean["power"]).any()
        assert np.isfinite(clean["forward"]).any()
        history=[]
        bad,failures=engine.replay(p,lambda s,e,r:history.append(s),{1:"marker",3:"segment",4:"imu",5:"disconnect"})
        assert [e["status"] for e in failures]==["accepted","rejected","accepted","rejected","rejected","rejected","accepted","accepted"]
        assert bad["chirps"]==32
        for i in [1,3,4,5]:
            assert np.array_equal(history[i-1]["power"],history[i]["power"],equal_nan=True)
        assert np.allclose(bad["track"][-1],clean["track"][-1])
        targets=[(-1.15,3.46),(2.,5.48)]
        def peak(s,truth):
            xx,yy=np.meshgrid(s["x_m"],s["y_m"])
            roi=(xx-truth[0])**2+(yy-truth[1])**2<.6**2
            i,j=np.unravel_index(np.nanargmax(np.where(roi,s["power"],np.nan)),roi.shape)
            return [float(xx[i,j]/.3048),float(yy[i,j]/.3048)]
        truth=np.array(targets)/.3048
        peaks=np.array([peak(clean,t) for t in targets])
        assert np.max(np.linalg.norm(peaks-truth,axis=1))<1.
        from .display import render
        render(clean,(1360,650)).save(dest/"synthetic-map.png")
        report=dict(source="Synthetic regression; independent measured-mark simulation. No field score.",
                    raw_session=str(p),events=events,fault_events=failures,clean_chirps=64,after_faults=32,
                    replay_wall_s=elapsed,updates=[s["chirps"] for s in snapshots],
                    map_replay_equal=True,previous_map_unchanged_on_fault=True,final_field_pose_equal=True,
                    target_truth_ft=truth,nearest_peaks_ft=peaks,sha256=hashlib.sha256(clean["power"].tobytes()).hexdigest())
        store.write(dest/"verification.json",report)
        return report
    finally:
        store.ROOT=old
