//! What a whole validation report says: its status and its score, as `ValidationReport` in Python counts them.

use crate::{Severity, Stop};

#[derive(Debug, PartialEq)]
pub struct Verdict {
    pub status: &'static str,
    /// Nothing where nothing was checked.
    pub score: Option<f64>,
    pub errors: u32,
    pub warnings: u32,
    pub infos: u32,
}

impl Verdict {
    /// Of every result of the report, with whether it passed.
    pub fn of(results: impl IntoIterator<Item = (Severity, bool)>) -> Result<Self, Stop> {
        let (mut errors, mut warnings, mut infos) = (0_u32, 0_u32, 0_u32);
        let (mut total, mut good, mut any) = (0.0_f64, 0.0_f64, false);
        for (severity, passed) in results {
            let (weight, count) = match severity {
                Severity::Error => (3.0, &mut errors),
                Severity::Warning => (1.5, &mut warnings),
                Severity::Info => (0.4, &mut infos),
            };
            any = true;
            total += weight;
            if passed {
                good += weight;
            } else {
                *count += 1;
            }
        }
        let status = match (any, errors, warnings, infos) {
            (false, ..) => "skipped",
            (_, 1.., ..) => "errors",
            (_, _, 1.., _) => "warnings",
            (_, _, _, 1..) => "info",
            _ => "passed",
        };
        let score = any.then(|| {
            let ratio = good / total;
            let ratio = if errors > 0 { ratio.min(0.5 / (1.0 + f64::from(errors))) } else { ratio };
            format!("{ratio:.4}").parse().map_err(|_| Stop::Forward("a score that is no number"))
        });
        Ok(Self { status, score: score.transpose()?, errors, warnings, infos })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn an_error_caps_the_score() {
        let of = |rows: &[(Severity, bool)]| {
            let verdict = Verdict::of(rows.iter().copied()).unwrap();
            (verdict.status, verdict.score)
        };
        assert_eq!(of(&[]), ("skipped", None));
        assert_eq!(of(&[(Severity::Error, true), (Severity::Info, true)]), ("passed", Some(1.0)));
        assert_eq!(of(&[(Severity::Error, true), (Severity::Warning, false)]), ("warnings", Some(0.6667)));
        assert_eq!(of(&[(Severity::Error, true), (Severity::Info, false)]), ("info", Some(0.8824)));
        assert_eq!(of(&[(Severity::Error, false), (Severity::Warning, true)]), ("errors", Some(0.25)));
    }
}
