"""Signed free-plate modes and reciprocal point mobility from orthotropic bending energy."""
import argparse
from dataclasses import dataclass
import json
from pathlib import Path

import numpy as np
from numpy.polynomial import Legendre
from numpy.polynomial.legendre import leggauss, legvander
from scipy.linalg import eigh
from scipy.optimize import linear_sum_assignment


@dataclass(frozen=True)
class Plate:
    length_x: float
    length_y: float
    thickness: float
    density: float
    young_x: float
    young_y: float
    shear: float
    poisson_yx: float


def basis_grams(length, degree):
    nodes, weights = leggauss(degree+1)
    derivatives = []
    for d in range(3):
        values = np.array([Legendre.basis(i).deriv(d)(nodes) * (2/length)**d
                           * np.sqrt((2*i+1)/length) for i in range(degree+1)])
        derivatives.append(values)
    def gram(a, b):
        return (derivatives[a] * (weights * length/2)) @ derivatives[b].T
    return gram


@dataclass
class PlateModes:
    plate: Plate
    degree: int
    frequencies: np.ndarray
    coefficients: np.ndarray

    def at(self, x_fraction, y_fraction):
        point = np.asarray([x_fraction, y_fraction])
        if not np.isfinite(point).all() or np.any(np.abs(point - .5) > .5):
            raise ValueError("point must lie on the plate")
        def values(length, fraction):
            return legvander(2*fraction-1, self.degree).ravel() * np.sqrt((2*np.arange(self.degree+1)+1)/length)
        basis = np.kron(values(self.plate.length_x, x_fraction), values(self.plate.length_y, y_fraction))
        return basis @ self.coefficients

    def mobility(self, drive, receive, frequencies, damping_ratio):
        frequency = np.asarray(frequencies, dtype=float)
        if not 0 < damping_ratio < 1 or not np.isfinite(frequency).all() or np.any(frequency <= 0):
            raise ValueError("expected positive finite frequencies and a damping ratio between zero and one")
        w = 2*np.pi*frequency[:, None]
        modes = 2*np.pi*self.frequencies
        return (1j*w/(modes**2 - w**2 + 2j*damping_ratio*modes*w)) @ (self.at(*drive)*self.at(*receive))


def solve_free_plate(plate, degree):
    material = [plate.length_x, plate.length_y, plate.thickness, plate.density,
                plate.young_x, plate.young_y, plate.shear]
    if not np.isfinite(material).all() or min(material)<=0 or not 3 <= degree <= 24:
        raise ValueError("invalid plate dimensions, stiffness, density or basis degree")
    denominator = 1.-plate.poisson_yx**2*plate.young_x/plate.young_y
    if not np.isfinite(denominator) or denominator <= 0:
        raise ValueError("bending stiffness must be positive")
    x, y = basis_grams(plate.length_x, degree), basis_grams(plate.length_y, degree)
    cross = np.kron(x(2,0), y(0,2))
    stiffness = plate.thickness**3 / 12 * (
        plate.young_x/denominator*np.kron(x(2,2),y(0,0)) +
        plate.young_y/denominator*np.kron(x(0,0),y(2,2)) +
        plate.poisson_yx*plate.young_x/denominator*(cross + cross.T) +
        4*plate.shear*np.kron(x(1,1),y(1,1)))
    # Constant and linear displacements have zero curvature and span all three rigid motions.
    elastic = np.arange((degree+1)**2)
    elastic = elastic[~np.isin(elastic, [0,1,degree+1])]
    density_area = plate.density*plate.thickness
    squared, vectors = eigh(stiffness[np.ix_(elastic, elastic)]/density_area)
    if np.any(squared <= 0):
        raise ValueError("unexpected nonpositive elastic mode")
    coefficients = np.zeros(((degree+1)**2, len(elastic)))
    coefficients[elastic] = vectors / np.sqrt(density_area)
    return PlateModes(plate,degree,np.sqrt(squared)/(2*np.pi),coefficients)


SHAPES = [(2,0),(1,1),(0,2),(2,2)]
MEASURED_HZ = [[20.0,55.3,105.3,134.8],[20.0,53.0,111.7,134.9]]


def specimen():
    rows = []
    for poisson in (.15,.30,.45):
        board = Plate(.69886,.49791,.00926,481.05,.501e9,3.797e9,1.618e9,poisson)
        for degree in (6,8,10):
            modes = solve_free_plate(board,degree)
            weights = modes.coefficients[[a*(degree+1)+b for a,b in SHAPES]]
            basis, matched = linear_sum_assignment(-abs(weights))
            assert np.array_equal(basis,np.arange(len(SHAPES)))
            frequencies = modes.frequencies[matched]
            one = (.25,.2)
            two = (.72,.67)
            freq = np.geomspace(10,500,200)
            drive = modes.mobility(one,one,freq,.01)
            forward = modes.mobility(one,two,freq,.01)
            reverse = modes.mobility(two,one,freq,.01)
            row = dict(poisson=poisson,degree=degree,indices=matched.tolist(),hz=frequencies.tolist(),
                       errorHz=(frequencies-np.array(MEASURED_HZ)).tolist(),
                       massNormError=float(np.max(abs(board.density*board.thickness*modes.coefficients.T@modes.coefficients-np.eye(len(modes.frequencies))))),
                       minCollocatedRealMobility=float(drive.real.min()),reciprocityMax=float(abs(forward-reverse).max()),
                       twistMidlineAbs=float(abs(modes.at(.5,.2)[matched[1]])),
                       twistOffAxisAbs=float(abs(modes.at(*one)[matched[1]])))
            if degree==10 and poisson==.30:
                # Eigenvector sign is arbitrary; orient each field to its assigned polynomial.
                signs = np.sign(weights[basis,matched])
                row["massNormalizedModeGrid"] = [[(modes.at(ix/16,iy/12)[matched]*signs).tolist()
                                                   for ix in range(17)] for iy in range(13)]
            rows.append(row)
    return dict(source="https://doi.org/10.3390/ma17051004",attribution="He et al., Materials 17 (2024) 1004, CC BY 4.0, specimen A, Tables 1, 3 and 4.",
                lengthsM=[.69886,.49791,.00926],densityKgM3=481.05,moduliPa=[.501e9,3.797e9,1.618e9],
                shapes=SHAPES,measuredHz=MEASURED_HZ,rows=rows)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args=parser.parse_args()
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(specimen(),indent=2,allow_nan=False)+"\n",encoding="utf-8")
