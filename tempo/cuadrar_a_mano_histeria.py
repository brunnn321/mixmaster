import sys, numpy as np, librosa, soundfile as sf
from mutagen.flac import FLAC
D, M, OUT = sys.argv[1], sys.argv[2], sys.argv[3]
FUERZA, VENT, PRE, XF = 0.6, 0.08, 0.010, 0.004
y, sr = librosa.load(D, sr=None, mono=False); y = np.atleast_2d(y)
mono = y.mean(0)
env = librosa.onset.onset_strength(y=mono, sr=sr, hop_length=128)
tenv = librosa.times_like(env, sr=sr, hop_length=128)
e2 = librosa.onset.onset_strength(y=mono, sr=sr, hop_length=512)
_, bt = librosa.beat.beat_track(onset_envelope=e2, sr=sr, hop_length=512, bpm=90, tightness=400, units='time')
T = 60/90.0
off = np.median(bt - T*np.round((bt-bt[0])/T)) # fase del pulso a 90 exactos
off = off - T*np.floor(off/T)
grid = np.arange(off, y.shape[1]/sr, T)
print('fase', round(off,4))
ons = librosa.onset.onset_detect(onset_envelope=env, sr=sr, hop_length=128, units='time')
fuerza = np.interp(ons, tenv, env)
o2=[]
for g in grid:
    k = np.where(np.abs(ons-g) < VENT)[0]
    if len(k): o2.append(ons[k[np.argmax(fuerza[k])]]-g)
off += np.median(o2); off -= T*np.floor(off/T); grid = np.arange(off, y.shape[1]/sr, T)
print('fase fina', round(off,4))
src, dst = [], []
for g in grid:
    k = np.where(np.abs(ons-g) < VENT)[0]
    if len(k)==0: continue
    s = ons[k[np.argmax(fuerza[k])]]
    if src and s <= src[-1] + 0.2: continue
    src.append(s); dst.append(s + FUERZA*(g-s))
src, dst = np.array(src), np.array(dst)
print('anclas', len(src), 'de', len(grid), 'pulsos')
print('error antes ms: medio %.1f  p95 %.1f  max %.1f' % tuple(np.percentile(np.abs(src-np.interp(src,grid,grid)-0),[50,95,100])*0) if False else '')
err_a = np.array([np.min(np.abs(grid-s)) for s in src])*1000
err_d = np.array([np.min(np.abs(grid-t)) for t in dst])*1000
print('antes ms  p50 %.1f p95 %.1f max %.1f' % (np.median(err_a), np.percentile(err_a,95), err_a.max()))
print('despues ms p50 %.1f p95 %.1f max %.1f' % (np.median(err_d), np.percentile(err_d,95), err_d.max()))
cs = np.r_[0.0, src-PRE, y.shape[1]/sr]
shift0 = dst[0]-src[0]
cd = np.r_[0.0, dst-PRE, y.shape[1]/sr + (dst[-1]-src[-1])]
n_out = int(cd[-1]*sr)+1
out = np.zeros((y.shape[0], n_out)); xf = int(XF*sr)
gaps=[]
for i in range(len(cs)-1):
    a = int(cs[i]*sr); L = int(round((cd[i+1]-cd[i])*sr)); o = int(cd[i]*sr)
    if i==0:  # arranque: se corre entero
        a = int(round((cs[1]-cd[1])*sr))
    gaps.append((cd[i+1]-cd[i])-(cs[i+1]-cs[i]))
    seg = y[:, max(a,0):a+L+xf].copy()
    if a < 0: seg = np.pad(seg, ((0,0),(-a,0)))
    if seg.shape[1] < L+xf: seg = np.pad(seg, ((0,0),(0,L+xf-seg.shape[1])))
    if i>0: seg[:, :xf] *= np.linspace(0,1,xf)
    seg[:, L:] *= np.linspace(1,0,xf)
    e = min(n_out, o+L+xf); out[:, o:e] += seg[:, :e-o]
gaps=np.abs(gaps[1:])*1000
print('ajuste por corte ms p50 %.1f p95 %.1f max %.1f' % (np.median(gaps), np.percentile(gaps,95), gaps.max()))
out = out[:, int(round((off+3*T)*sr)):]  # el pulso 1 del compas cae en 0:00
print('muestras sobre 1.0 (vienen del mp3)', (np.abs(out)>1).sum())
out = np.clip(out, -1, 1)
sf.write(OUT, out.T, sr, subtype='PCM_24')
f = FLAC(OUT); f['BPM']='90'; f['TEMPO']='90'; f.save()
print('ok', OUT)
