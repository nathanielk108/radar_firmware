from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import numpy as np
from radar import store,parked_range as parked
from radar.live_range import LiveRange

class LiveRangeTests(unittest.TestCase):
    def test_unique_spectra_rolling_window_loss_and_epoch(self):
        freq=np.arange(0.,50001,100)
        shape=(2,4,len(freq))
        ref=np.ones(shape)*1e-8
        check=ref+np.random.default_rng(5).normal(0,1e-12,shape)
        key=dict(program=dict(duration_us=330.,slope_hz_s=6e11),sample_rate_hz=10e6)
        p=dict(training={},settings=key,if_hz=freq.tolist(),empty_power=ref.tolist(),check_power=check.tolist(),
               offset_ft={'strict':None,'amplitude':None})
        p['id']=store.digest(p)
        live=LiveRange(p)
        with TemporaryDirectory() as tmp:
            def feed(n,epoch=1,clipped=False):
                folder=Path(tmp)/'slope-windows'/f'window-{n}'
                store.write(folder/'waveform.json',dict(condition='triangle318',status='complete',live_range=True,
                                                       capture_sequence=n,continuity_epoch=epoch))
                measured=ref.copy()
                measured[:,0]+=n*1e-10*np.exp(-.5*((freq-12000)/1100)**2)
                if clipped:measured[0]=np.nan
                datum=dict(key=key,width_s=.85*330e-6,power=measured,if_hz=freq,
                           source={},clip_counts=[],valid_repeats=[[],[]])
                with patch.object(parked,'session_spectra',return_value=datum):
                    return live.feed(folder)
            frames=[feed(n) for n in range(1,6)]
            self.assertEqual([f['windows_used'] for f in frames],[1,2,3,4,4])
            self.assertTrue(frames[-1]['overlaps_previous_fit'])
            self.assertFalse(frames[3]['overlaps_previous_fit'])
            self.assertLess(np.nanmax(frames[0]['signed_excess']),np.nanmax(frames[4]['signed_excess']))
            self.assertFalse(feed(5)['new_measurement'])
            skipped=feed(7)
            self.assertTrue(skipped['sequence_gap'])
            self.assertEqual(skipped['windows_used'],1)
            clipped=feed(8,clipped=True)
            self.assertEqual(clipped['rx_valid'],[False,True])
            self.assertTrue(np.isfinite(clipped['signed_excess'][1]).all())
            self.assertEqual(feed(9)['windows_used'],1)
            self.assertEqual(feed(10,epoch=2)['windows_used'],1)
            self.assertFalse(feed(7,epoch=1)['new_measurement'])

    def test_lossless_scope_codes_and_volts_agree(self):
        with TemporaryDirectory() as tmp:
            base=Path(tmp);folder=base/'slope-windows'/'window-000001';folder.mkdir(parents=True)
            layout=store.defaults()
            store.write(base/'layout.json',layout);store.write(base/'manifest.json',dict(
                session='interface-test',layout_hash=store.digest(layout),settings={},synthetic=False))
            fs=4e6;n=160000;t=np.arange(n)/fs
            opts={'ACQ:MODE':'RTIM','TRIG:EDGE:SOUR':'CHAN1'}
            channels=[];volts=[]
            for ch,span in ((1,16),(2,1)):
                for k,v in dict(DISP='1',COUP='DC',INV='0',BWL='0',PROB='10',RANG=str(span),OFFS='0').items():
                    opts[f'CHAN{ch}:{k}']=v
                raw=(128+np.rint(35*np.sin(2*np.pi*ch*14000*t))).astype(np.uint8)
                file=f'analog-ch{ch}.bin';raw.tofile(folder/file)
                step=span/250
                channels.append(dict(file=file,preamble=[0,0,n,1,1/fs,-.002,0,step,0,128]))
                volts.append(((raw.astype(float)-128)*step).astype('f4'))
            store.write(folder/'capture.json',dict(triggered=True,scope={'idn':'simulated scope interface'},scope_settings=opts,
                        analog_channels=channels,clip_or_hole_samples=[0,0],raw_saved=True))
            prog=dict(mode='triangle',min_hz=5705000000,max_hz=5900000000,steps=254,span_hz=195000000,
                      duration_us=330.,delay_us=0,slope_hz_s=195e6/330e-6,cycle_us=660.)
            store.write(folder/'waveform.json',dict(condition='triangle318',status='complete',scene_stationary=None,
                live_range=True,capture_sequence=1,continuity_epoch=1,repeat=1,program=prog,
                active_readback=dict(prog,state='active'),stopped_readback=dict(prog,state='stopped'),
                scope_host_bounds_s=[1.05,1.09],start_ack_host_s=1.,firmware_settle_s=.02,stop_command_host_s=1.11))
            raw=parked.session_spectra(base,False,window_only=folder)
            np.save(folder/'analog-volts.npy',np.array(volts))
            saved=parked.session_spectra(base,False,window_only=folder)
            np.testing.assert_allclose(raw['power'][:,0],saved['power'][:,0])
