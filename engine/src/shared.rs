//! What keeps copying a game and fighting with it cheap: parts its copies share until one of them
//! changes it (`Shared`), and short lists that need no heap (`Few`).
//!
//! Search, the hints of sim/src/tactics.rs and the ordering of a board copy a whole game for every
//! fight they try, and a fight touches one or two of its eight players: copying the rest, the card
//! pool and the lists of cards took more time than fighting.

use std::ops::{Deref, DerefMut};
use std::sync::Arc;

use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(transparent)]
pub struct Shared<T>(Arc<T>);

impl<T> From<T> for Shared<T> {
    fn from(x: T) -> Shared<T> {
        Shared(Arc::new(x))
    }
}

impl<T> Deref for Shared<T> {
    type Target = T;
    fn deref(&self) -> &T {
        &self.0
    }
}

impl<T: Clone> DerefMut for Shared<T> {
    /// Copies the part first if another game still shares it.
    fn deref_mut(&mut self) -> &mut T {
        Arc::make_mut(&mut self.0)
    }
}

impl<T: Clone> Shared<T> {
    /// Makes this the part `from` holds, without touching its count of holders where that can be helped:
    /// many threads at once fight with copies of one game.
    pub fn back_to(&mut self, from: &Shared<T>) {
        if Arc::ptr_eq(&self.0, &from.0) {
            return;
        }
        match Arc::get_mut(&mut self.0) {
            Some(own) => own.clone_from(from),
            None => *self = from.clone(),
        }
    }
}

impl<T> FromIterator<T> for Shared<Vec<T>> {
    fn from_iter<I: IntoIterator<Item = T>>(it: I) -> Shared<Vec<T>> {
        Vec::from_iter(it).into()
    }
}

impl<'a, T> IntoIterator for &'a Shared<Vec<T>> {
    type Item = &'a T;
    type IntoIter = std::slice::Iter<'a, T>;
    fn into_iter(self) -> Self::IntoIter {
        self.0.iter()
    }
}

/// A list whose first `N` items need no heap.
pub struct Few<T, const N: usize> {
    n: usize,
    here: [T; N],
    /// All of them, once there are more than `N`.
    more: Vec<T>,
}

impl<T: Copy + Default, const N: usize> Default for Few<T, N> {
    fn default() -> Few<T, N> {
        Few { n: 0, here: [T::default(); N], more: Vec::new() }
    }
}

impl<T: Copy + Default, const N: usize> Few<T, N> {
    pub fn push(&mut self, x: T) {
        if self.n < N {
            self.here[self.n] = x;
        } else {
            if self.n == N {
                self.more.extend_from_slice(&self.here);
            }
            self.more.push(x);
        }
        self.n += 1;
    }
}

impl<T, const N: usize> Deref for Few<T, N> {
    type Target = [T];
    fn deref(&self) -> &[T] {
        if self.n <= N { &self.here[..self.n] } else { &self.more }
    }
}

impl<T: Copy + Default, const N: usize> FromIterator<T> for Few<T, N> {
    fn from_iter<I: IntoIterator<Item = T>>(it: I) -> Few<T, N> {
        let mut out = Few::default();
        it.into_iter().for_each(|x| out.push(x));
        out
    }
}
