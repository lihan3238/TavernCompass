//! The one matrix product of the network (net.rs): rows times weights that never change.
//!
//! The weights are laid out once, as the network loads, the way the product reads them: panels of 16
//! outputs, input by input. (A general sgemm lays them out anew at every call, which for the few rows of a
//! search costs as much as the product.) Six rows by one panel is what the registers of a CPU with AVX2
//! hold; an older one runs the same loops as the compiler makes them.

use std::arch::x86_64::{_mm256_add_ps, _mm256_broadcast_ss, _mm256_fmadd_ps, _mm256_load_ps, _mm256_loadu_ps, _mm256_setzero_ps, _mm256_storeu_ps};
use std::sync::LazyLock;

/// Outputs in a panel, and the rows done at a time.
const WIDE: usize = 16;
const TALL: usize = 6;

/// Whether this CPU has AVX2 and FMA (all since 2013).
pub static AVX2: LazyLock<bool> = LazyLock::new(|| is_x86_feature_detected!("avx2") && is_x86_feature_detected!("fma"));

#[repr(C, align(32))]
#[derive(Clone, Copy)]
struct Line([f32; WIDE]);

pub struct Panels {
    lines: Vec<Line>,
    inp: usize,
    out: usize,
}

impl Panels {
    /// From torch.nn.Linear's weights, [out, inp].
    pub fn new(w: &[f32], inp: usize, out: usize) -> Panels {
        assert_eq!(w.len(), inp * out);
        let mut lines = vec![Line([0.0; WIDE]); out.div_ceil(WIDE) * inp];
        for (j, row) in w.chunks_exact(inp).enumerate() {
            for (i, v) in row.iter().enumerate() {
                lines[j / WIDE * inp + i].0[j % WIDE] = *v;
            }
        }
        Panels { lines, inp, out }
    }

    /// y[rows × out] += x[rows × inp] wᵀ
    pub fn add(&self, x: &[f32], rows: usize, y: &mut [f32]) {
        assert!(x.len() >= rows * self.inp && y.len() >= rows * self.out);
        let avx2 = *AVX2;
        for (p, panel) in self.lines.chunks_exact(self.inp).enumerate() {
            let at = p * WIDE;
            let n = (self.out - at).min(WIDE);
            for r in (0..rows).step_by(TALL) {
                let tall = (rows - r).min(TALL);
                let x = &x[r * self.inp..(r + tall) * self.inp];
                let mut sums = [[0.0f32; WIDE]; TALL];
                // SAFETY: `avx2` says the CPU has what the functions are compiled for.
                match tall {
                    _ if !avx2 => plain(x, panel, &mut sums),
                    1 => unsafe { tile::<1>(x, panel, &mut sums) },
                    2 => unsafe { tile::<2>(x, panel, &mut sums) },
                    3 => unsafe { tile::<3>(x, panel, &mut sums) },
                    4 => unsafe { tile::<4>(x, panel, &mut sums) },
                    5 => unsafe { tile::<5>(x, panel, &mut sums) },
                    _ => unsafe { tile::<6>(x, panel, &mut sums) },
                }
                for (k, sum) in sums[..tall].iter().enumerate() {
                    y[(r + k) * self.out + at..][..n].iter_mut().zip(sum).for_each(|(a, b)| *a += b);
                }
            }
        }
    }
}

/// `ROWS` rows of x (one after the other) by one panel.
#[target_feature(enable = "avx2,fma")]
fn tile<const ROWS: usize>(x: &[f32], panel: &[Line], sums: &mut [[f32; WIDE]; TALL]) {
    let inp = panel.len();
    assert!(x.len() == ROWS * inp && ROWS <= TALL);
    let mut half = [[_mm256_setzero_ps(); 2]; ROWS];
    for (i, w) in panel.iter().enumerate() {
        // SAFETY: a line is 16 floats at an address that 32 divides; x holds ROWS × inp.
        unsafe {
            let (left, right) = (_mm256_load_ps(w.0.as_ptr()), _mm256_load_ps(w.0.as_ptr().add(8)));
            for (r, h) in half.iter_mut().enumerate() {
                let v = _mm256_broadcast_ss(x.get_unchecked(r * inp + i));
                h[0] = _mm256_fmadd_ps(v, left, h[0]);
                h[1] = _mm256_fmadd_ps(v, right, h[1]);
            }
        }
    }
    for (h, sum) in half.iter().zip(sums) {
        // SAFETY: a row of sums is 16 floats.
        unsafe {
            for (k, v) in h.iter().enumerate() {
                let to = sum.as_mut_ptr().add(8 * k);
                _mm256_storeu_ps(to, _mm256_add_ps(_mm256_loadu_ps(to), *v));
            }
        }
    }
}

/// The same without AVX2.
fn plain(x: &[f32], panel: &[Line], sums: &mut [[f32; WIDE]; TALL]) {
    for (row, sum) in x.chunks_exact(panel.len()).zip(sums) {
        for (v, w) in row.iter().zip(panel) {
            sum.iter_mut().zip(&w.0).for_each(|(s, w)| *s += v * w);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_product_is_the_product() {
        let mut rng = hsbg_engine::rng::Rng::new(3);
        let mut random = |n: usize| -> Vec<f32> { (0..n).map(|_| (rng.next_u64() % 2001) as f32 / 1000.0 - 1.0).collect() };
        for (rows, inp, out) in [(1, 5, 1), (6, 33, 16), (13, 40, 35), (8, 7, 48)] {
            let (x, w) = (random(rows * inp), random(inp * out));
            let mut y = vec![1.0; rows * out];
            Panels::new(&w, inp, out).add(&x, rows, &mut y);
            for r in 0..rows {
                for j in 0..out {
                    let want = 1.0 + (0..inp).map(|i| x[r * inp + i] as f64 * w[j * inp + i] as f64).sum::<f64>();
                    assert!((y[r * out + j] as f64 - want).abs() < 1e-5, "{rows} x {inp} x {out}: row {r}, output {j}");
                }
            }
            let mut old = [[0.0; WIDE]; TALL];
            let n = rows.min(TALL);
            let panels = Panels::new(&w, inp, out);
            plain(&x[..n * inp], &panels.lines[..inp], &mut old);
            assert!((0..n).all(|r| (old[r][0] + 1.0 - y[r * out]).abs() < 1e-5));
        }
    }
}
