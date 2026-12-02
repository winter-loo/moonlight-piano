"""Simply supported structural prior for a coupled, full-area board development pack."""
import argparse
from pathlib import Path

import numpy as np
from scipy.signal import fftconvolve

from .bridge_capture import SPEED_MPS, microphone_pair
from .free_plate import Plate

BOARD = Plate(1.30, 1.65, .00926, 481.05, .501e9, 3.797e9, 1.618e9, .30)


def modes(order):
    if not 1 <= order <= 512:
        raise ValueError("the keyboard pack supports 1 through 512 board modes")
    plate = BOARD
    # Each (m,n) has at least max(m,n)-1 lower modes on its own row or column.
    m, n = np.meshgrid(np.arange(1,order+1),np.arange(1,order+1),indexing="ij")
    kx, ky = m*np.pi/plate.length_x, n*np.pi/plate.length_y
    denom = 1-plate.poisson_yx**2 * plate.young_x/plate.young_y
    squared = plate.thickness**2/(12*plate.density) * (
        plate.young_x/denom*kx**4 + 2*(plate.poisson_yx*plate.young_x/denom+2*plate.shear)*kx**2*ky**2
        + plate.young_y/denom*ky**4)
    f = np.sqrt(squared)/(2*np.pi)
    kept = np.argsort(f.ravel(),kind="stable")[:order]
    return m.ravel()[kept], n.ravel()[kept], f.ravel()[kept]


def shapes(m, n, x, y):
    return np.sin(np.pi*np.asarray(x)[:,None]*m) * np.sin(np.pi*np.asarray(y)[:,None]*n)


def candidate_pack(base, order):
    m, n, f = modes(order)
    ports = shapes(m,n,np.linspace(.08,.92,88),np.linspace(.34,.59,88))
    pickups = shapes(m,n,[.25,.75],[.40,.40])
    mass = BOARD.length_x*BOARD.length_y*BOARD.thickness*BOARD.density/4
    lines = []
    inserted = False
    for line in base.splitlines():
        if line.startswith("instrument_id="):
            line = f"instrument_id=development-supported-board-{order}"
        if line.startswith("board_mode="):
            if not inserted:
                for idx, hz in enumerate(f):
                    t60 = np.log(1000)/(2*np.pi*hz*.01)
                    values = [hz,t60,mass,*pickups[:,idx],*ports[:,idx]]
                    lines.append("board_mode="+",".join(f"{v:.15g}" for v in values))
                inserted = True
        else:
            lines.append(line)
    if not inserted:
        raise ValueError("keyboard template has no board modes")
    return "\n".join(lines)+"\n"


def surface_pressure(velocity, rate, center, layout, grid):
    if velocity.ndim != 2 or not np.isfinite(velocity).all() or rate<=0 or min(grid)<1 or center[2]<=0:
        raise ValueError("expected a signed modal field and an above-board receiver")
    m, n, _ = modes(velocity.shape[1])
    nx, ny = grid
    x, y = np.meshgrid((np.arange(nx)+.5)/nx,(np.arange(ny)+.5)/ny,indexing="ij")
    field = shapes(m,n,x.ravel(),y.ravel())
    x, y = BOARD.length_x*(x.ravel()-.5), BOARD.length_y*(y.ravel()-.465)
    area = BOARD.length_x*BOARD.length_y/(nx*ny)
    # A zero-rest initial condition fixes the first modal acceleration sample.
    accelerations = np.diff(velocity,axis=0,prepend=np.zeros((1,len(m))))*rate
    pcm = np.zeros((len(velocity),2))
    for channel,(point,axis) in enumerate(microphone_pair(center,layout,None)):
        paths = np.column_stack((x-point[0],y-point[1],np.full_like(x,-point[2])))
        distance = np.linalg.norm(paths,axis=1)
        gain = 1.2*area/(2*np.pi*distance)
        if axis is not None:
            gain *= (1.+np.clip((paths@axis)/distance,-1.,1.))*.5
        travel = distance*rate/SPEED_MPS
        delay = travel.astype(np.intp)
        alpha = travel - delay
        start = int(delay.min())
        delays = delay-start
        length = delays.max()+2
        for i, weights in enumerate(field.T):
            first = np.bincount(delays,weights*gain*(1-alpha),minlength=length)
            second = np.bincount(delays+1,weights*gain*alpha,minlength=length)
            active = np.flatnonzero(accelerations[:,i])
            if active.size and active[0]+start < len(velocity):
                at = active[0]+start
                tail = fftconvolve(accelerations[active[0]:,i],first+second)
                pcm[at:,channel] += tail[:len(velocity)-at]
    return pcm


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("template",type=Path)
    parser.add_argument("output",type=Path)
    parser.add_argument("--order",type=int,required=True)
    args=parser.parse_args()
    args.output.write_text(candidate_pack(args.template.read_text(),args.order),encoding="utf-8",newline="\n")
