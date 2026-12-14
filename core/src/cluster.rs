//! Le regroupement des documents : hiérarchique, « average », coupé à un seuil de distance cosinus.
//!
//! Même résultat que `AgglomerativeClustering(metric="cosine", linkage="average",
//! distance_threshold=t)` de scikit-learn, qui appelle `scipy.cluster.hierarchy.linkage` (chaîne
//! des plus proches voisins, portée ici telle quelle, égalités comprises) et ne garde que les
//! fusions de distance strictement inférieure à *t*.
//!
//! La différence est dans la façon :
//! - les distances viennent directement des vecteurs creux (TF-IDF), en parallèle, sans jamais
//!   former la matrice dense documents × vocabulaire (des gigaoctets pour 10 000 documents) ;
//! - la chaîne travaille sur place : 8 octets par paire de documents, 400 Mo pour 10 000, là où
//!   scipy en prend le double (il copie la matrice).
//!
//! Un vecteur nul (aucun mot retenu) est à distance 1 de tout : il reste seul. scikit-learn,
//! lui, refuse tout le regroupement.

use rayon::prelude::*;

/// Des vecteurs, un par document.
pub enum Vectors {
    /// Des lignes de *dim* nombres, à la suite.
    Dense { dim: usize, data: Vec<f64> },
    /// Format CSR de scipy : la ligne `i` a les colonnes `indices[indptr[i]..indptr[i + 1]]`,
    /// croissantes et sans doublon, de valeurs `data[…]`.
    Sparse {
        indptr: Vec<usize>,
        indices: Vec<usize>,
        data: Vec<f64>,
    },
}

/// Au-delà, la matrice des distances (n²/2 nombres de 8 octets) dépasserait 10 Go : refusé
/// avec un message plutôt que d'épuiser la mémoire.
pub const MAX_DOCUMENTS: usize = 50_000;

/// Une incohérence dans des vecteurs reçus de l'extérieur.
#[derive(Debug, PartialEq, Eq)]
pub struct Invalid(pub &'static str);

impl Vectors {
    pub fn rows(&self) -> usize {
        match self {
            Vectors::Dense { dim: 0, .. } => 0,
            Vectors::Dense { dim, data } => data.len() / dim,
            Vectors::Sparse { indptr, .. } => indptr.len().saturating_sub(1),
        }
    }

    /// Vérifie la forme : à faire avant tout calcul sur des vecteurs venus de Python.
    pub fn check(&self) -> Result<(), Invalid> {
        match self {
            Vectors::Dense { dim, data } => {
                if (*dim == 0 && !data.is_empty()) || (*dim > 0 && data.len() % dim != 0) {
                    return Err(Invalid("vecteurs denses : taille incohérente"));
                }
                if !data.iter().all(|v| v.is_finite()) {
                    return Err(Invalid("vecteurs : valeur infinie ou NaN"));
                }
            }
            Vectors::Sparse {
                indptr,
                indices,
                data,
            } => {
                if indices.len() != data.len()
                    || indptr.first().is_some_and(|&start| start != 0)
                    || indptr.last().is_some_and(|&end| end != data.len())
                    || indptr.windows(2).any(|w| w[0] > w[1])
                {
                    return Err(Invalid("vecteurs creux : indptr incohérent"));
                }
                let increasing = indptr
                    .windows(2)
                    .all(|w| indices[w[0]..w[1]].windows(2).all(|c| c[0] < c[1]));
                if !increasing {
                    return Err(Invalid("vecteurs creux : colonnes non triées ou en double"));
                }
                if !data.iter().all(|v| v.is_finite()) {
                    return Err(Invalid("vecteurs : valeur infinie ou NaN"));
                }
            }
        }
        if self.rows() > MAX_DOCUMENTS {
            return Err(Invalid(
                "plus de 50 000 documents à regrouper d'un coup : la mémoire n'y suffirait pas",
            ));
        }
        Ok(())
    }
}

/// Le groupe de chaque document, numéroté dans l'ordre d'apparition (0, 1, 2…).
pub fn cluster(vectors: &Vectors, threshold: f64) -> Result<Vec<usize>, Invalid> {
    vectors.check()?;
    let n = vectors.rows();
    if n < 2 {
        return Ok(vec![0; n]);
    }
    let mut distances = condensed_cosine(vectors);
    let merges = nn_chain(&mut distances, n);
    drop(distances);
    Ok(cut(&merges, n, threshold))
}

/// Une fusion : les groupes aux places `x < y`, à distance `distance` ; le nouveau prend la place `y`.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Merge {
    pub x: usize,
    pub y: usize,
    pub distance: f64,
}

/// Rang de la paire `i ≠ j` dans la matrice condensée de scipy (triangle supérieur, ligne à ligne).
fn condensed_index(n: usize, i: usize, j: usize) -> usize {
    let (i, j) = if i < j { (i, j) } else { (j, i) };
    n * i - i * (i + 1) / 2 + (j - i - 1)
}

/// Les distances cosinus entre toutes les paires, comme `pdist(X, "cosine")`, en parallèle.
fn condensed_cosine(vectors: &Vectors) -> Vec<f64> {
    let n = vectors.rows();
    let norms = norms(vectors);
    let mut distances = vec![0.0; n * (n - 1) / 2];
    let mut rows: Vec<&mut [f64]> = Vec::with_capacity(n);
    let mut rest = distances.as_mut_slice();
    for i in 0..n {
        let (row, tail) = rest.split_at_mut(n - i - 1);
        rows.push(row);
        rest = tail;
    }
    match vectors {
        Vectors::Dense { dim, data } => {
            rows.into_par_iter().enumerate().for_each(|(i, row)| {
                let x = &data[i * dim..(i + 1) * dim];
                for (offset, out) in row.iter_mut().enumerate() {
                    let j = i + 1 + offset;
                    let dot = dense_dot(x, &data[j * dim..(j + 1) * dim]);
                    *out = cosine_distance(dot, norms[i], norms[j]);
                }
            });
        }
        Vectors::Sparse {
            indptr,
            indices,
            data,
        } => {
            let postings = postings(indptr, indices, data);
            rows.into_par_iter().enumerate().for_each_init(
                || vec![0.0; n],
                |dots, (i, row)| {
                    for k in indptr[i]..indptr[i + 1] {
                        let posting = &postings[indices[k]];
                        let after = posting.partition_point(|&(j, _)| j <= i);
                        for &(j, value) in &posting[after..] {
                            dots[j] += data[k] * value; // par colonne croissante, comme en dense
                        }
                    }
                    for (offset, out) in row.iter_mut().enumerate() {
                        let j = i + 1 + offset;
                        *out = cosine_distance(dots[j], norms[i], norms[j]);
                        dots[j] = 0.0;
                    }
                },
            );
        }
    }
    distances
}

fn dense_dot(x: &[f64], y: &[f64]) -> f64 {
    x.iter().zip(y).map(|(a, b)| a * b).sum()
}

/// Les normes des lignes.
fn norms(vectors: &Vectors) -> Vec<f64> {
    let row_norm = |values: &[f64]| values.iter().map(|v| v * v).sum::<f64>().sqrt();
    match vectors {
        Vectors::Dense { dim, data } => data.chunks(*dim).map(row_norm).collect(),
        Vectors::Sparse { indptr, data, .. } => indptr
            .windows(2)
            .map(|w| row_norm(&data[w[0]..w[1]]))
            .collect(),
    }
}

fn cosine_distance(dot: f64, norm_x: f64, norm_y: f64) -> f64 {
    let norms = norm_x * norm_y;
    let similarity = dot / norms;
    if norms == 0.0 || !similarity.is_finite() {
        return 1.0; // un vecteur nul ne ressemble à rien ; un dépassement non plus (NaN casserait la chaîne)
    }
    1.0 - similarity.clamp(-1.0, 1.0)
}

/// Pour chaque colonne, les lignes qui l'ont, croissantes, avec leur valeur.
fn postings(indptr: &[usize], indices: &[usize], data: &[f64]) -> Vec<Vec<(usize, f64)>> {
    let columns = indices.iter().max().map_or(0, |&c| c + 1);
    let mut postings = vec![Vec::new(); columns];
    for (row, w) in indptr.windows(2).enumerate() {
        for k in w[0]..w[1] {
            postings[indices[k]].push((row, data[k]));
        }
    }
    postings
}

/// La chaîne des plus proches voisins de scipy (`_hierarchy.nn_chain`), liaison « average »,
/// sur place dans *distances*. Rend les fusions dans l'ordre où elles sont faites.
pub fn nn_chain(distances: &mut [f64], n: usize) -> Vec<Merge> {
    let mut size = vec![1_usize; n];
    let mut chain: Vec<usize> = Vec::with_capacity(n);
    let mut merges = Vec::with_capacity(n.saturating_sub(1));
    for _ in 1..n {
        if chain.is_empty() {
            chain.push(size.iter().position(|&s| s > 0).expect("un groupe reste"));
        }
        let (x, y, current_min) = loop {
            let x = chain[chain.len() - 1];
            // le précédent de la chaîne d'abord, pour ne pas tourner en rond
            let previous = chain.len().checked_sub(2).map(|k| chain[k]);
            let (mut y, mut current_min) = match previous {
                Some(p) => (p, distances[condensed_index(n, x, p)]),
                None => (usize::MAX, f64::INFINITY),
            };
            for (i, &ni) in size.iter().enumerate() {
                if ni == 0 || i == x {
                    continue;
                }
                let distance = distances[condensed_index(n, x, i)];
                if distance < current_min {
                    current_min = distance;
                    y = i;
                }
            }
            if previous == Some(y) {
                break (x, y, current_min);
            }
            chain.push(y);
        };
        chain.truncate(chain.len() - 2);
        let (x, y) = if x > y { (y, x) } else { (x, y) };
        let (nx, ny) = (size[x], size[y]);
        merges.push(Merge {
            x,
            y,
            distance: current_min,
        });
        size[x] = 0;
        size[y] = nx + ny;
        let (wx, wy) = (nx as f64, ny as f64);
        for (i, &ni) in size.iter().enumerate() {
            if ni == 0 || i == y {
                continue;
            }
            let (ix, iy) = (condensed_index(n, i, x), condensed_index(n, i, y));
            distances[iy] = (wx * distances[ix] + wy * distances[iy]) / (wx + wy);
        }
    }
    merges
}

/// Les groupes après les fusions de distance strictement inférieure à *threshold* : ce que fait
/// scikit-learn, qui défait les fusions de distance ≥ seuil (la liaison « average » ne revient
/// jamais en arrière : ce sont les dernières).
fn cut(merges: &[Merge], n: usize, threshold: f64) -> Vec<usize> {
    fn find(parent: &mut [usize], mut a: usize) -> usize {
        while parent[a] != a {
            parent[a] = parent[parent[a]];
            a = parent[a];
        }
        a
    }
    let mut parent: Vec<usize> = (0..n).collect();
    for merge in merges.iter().filter(|m| m.distance < threshold) {
        let (a, b) = (find(&mut parent, merge.x), find(&mut parent, merge.y));
        parent[a] = b;
    }
    let mut label_of_root = vec![usize::MAX; n];
    let mut next = 0;
    (0..n)
        .map(|i| {
            let root = find(&mut parent, i);
            if label_of_root[root] == usize::MAX {
                label_of_root[root] = next;
                next += 1;
            }
            label_of_root[root]
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn dense(rows: &[&[f64]]) -> Vectors {
        Vectors::Dense {
            dim: rows[0].len(),
            data: rows.concat(),
        }
    }

    /// La liaison « average » faite naïvement : distance moyenne entre tous les membres.
    fn naive_average(
        distance: impl Fn(usize, usize) -> f64,
        n: usize,
        threshold: f64,
    ) -> Vec<usize> {
        let mut groups: Vec<Vec<usize>> = (0..n).map(|i| vec![i]).collect();
        loop {
            let mut best: Option<(f64, usize, usize)> = None;
            for a in 0..groups.len() {
                for b in a + 1..groups.len() {
                    let total: f64 = groups[a]
                        .iter()
                        .flat_map(|&i| groups[b].iter().map(move |&j| (i, j)))
                        .map(|(i, j)| distance(i, j))
                        .sum();
                    let mean = total / (groups[a].len() * groups[b].len()) as f64;
                    if best.is_none_or(|(d, _, _)| mean < d) {
                        best = Some((mean, a, b));
                    }
                }
            }
            match best {
                Some((d, a, b)) if d < threshold => {
                    let merged = groups.remove(b);
                    groups[a].extend(merged);
                }
                _ => break,
            }
        }
        let mut labels = vec![0; n];
        groups.sort_by_key(|g| *g.iter().min().unwrap());
        for (label, group) in groups.iter().enumerate() {
            for &i in group {
                labels[i] = label;
            }
        }
        labels
    }

    #[test]
    fn close_documents_group_together() {
        let vectors = dense(&[&[1.0, 0.0], &[0.0, 1.0], &[0.99, 0.1], &[0.1, 0.99]]);
        assert_eq!(cluster(&vectors, 0.5).unwrap(), [0, 1, 0, 1]);
        assert_eq!(cluster(&vectors, 1.5).unwrap(), [0, 0, 0, 0]);
        assert_eq!(
            cluster(&vectors, 0.0).unwrap(),
            [0, 1, 2, 3],
            "seuil strict"
        );
    }

    #[test]
    fn sparse_and_dense_give_the_same_groups() {
        let rows: [&[f64]; 5] = [
            &[0.5, 0.0, 0.5, 0.0],
            &[0.0, 1.0, 0.0, 0.0],
            &[0.4, 0.0, 0.6, 0.0],
            &[0.0, 0.0, 0.0, 0.0],
            &[0.0, 0.9, 0.0, 0.1],
        ];
        let mut indptr = vec![0];
        let (mut indices, mut data) = (Vec::new(), Vec::new());
        for row in rows {
            for (column, &value) in row.iter().enumerate().filter(|(_, v)| **v != 0.0) {
                indices.push(column);
                data.push(value);
            }
            indptr.push(data.len());
        }
        let sparse = Vectors::Sparse {
            indptr,
            indices,
            data,
        };
        let expected = cluster(&dense(&rows), 0.85).unwrap();
        assert_eq!(cluster(&sparse, 0.85).unwrap(), expected);
        assert_eq!(expected, [0, 1, 0, 2, 1], "le vecteur nul reste seul");
    }

    #[test]
    fn the_chain_matches_the_naive_algorithm() {
        let mut seed = 7_u64;
        let mut next = || {
            seed = seed
                .wrapping_mul(6364136223846793005)
                .wrapping_add(1442695040888963407);
            (seed >> 33) as f64 / (1_u64 << 31) as f64
        };
        for _ in 0..30 {
            let n = 12;
            let data: Vec<f64> = (0..n * 3).map(|_| next()).collect();
            let vectors = Vectors::Dense { dim: 3, data };
            let distances = condensed_cosine(&vectors);
            for threshold in [0.01, 0.05, 0.2] {
                let naive = naive_average(|i, j| distances[condensed_index(n, i, j)], n, threshold);
                assert_eq!(cluster(&vectors, threshold).unwrap(), naive);
            }
        }
    }

    #[test]
    fn malformed_vectors_are_refused() {
        let unsorted = Vectors::Sparse {
            indptr: vec![0, 2],
            indices: vec![3, 1],
            data: vec![1.0, 1.0],
        };
        assert!(cluster(&unsorted, 0.5).is_err());
        let short = Vectors::Sparse {
            indptr: vec![0, 3],
            indices: vec![1],
            data: vec![1.0],
        };
        assert!(cluster(&short, 0.5).is_err());
        let ragged = Vectors::Dense {
            dim: 3,
            data: vec![1.0; 4],
        };
        assert!(cluster(&ragged, 0.5).is_err());
    }

    #[test]
    fn nan_and_infinite_values_are_refused_instead_of_panicking() {
        let nan = dense(&[&[f64::NAN, 1.0], &[1.0, 0.0]]);
        assert!(cluster(&nan, 0.5).is_err());
        let infinite = Vectors::Sparse {
            indptr: vec![0, 1, 2],
            indices: vec![0, 1],
            data: vec![f64::INFINITY, 1.0],
        };
        assert!(cluster(&infinite, 0.5).is_err());
    }

    #[test]
    fn too_many_documents_are_refused_before_allocating() {
        let many = Vectors::Dense {
            dim: 1,
            data: vec![1.0; MAX_DOCUMENTS + 1],
        };
        assert!(cluster(&many, 0.5).is_err());
    }
}
