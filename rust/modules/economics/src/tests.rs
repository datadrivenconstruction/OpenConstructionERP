//! The results are those of `economics/calc.py` for the same lines.

use serde_json::json;

use crate::{
    calc::{Figures, Flow, money, ratio, total},
    day_sent, money_sent, rate_sent,
    registers::{Cover, backed},
    wide::{LONG, USUAL, Wide},
};

fn wide(text: &str) -> Wide {
    Wide::read(text).unwrap()
}

fn flow(line: (&str, &str, &str, i32, i32, &str)) -> Flow {
    let (kind, mode, amount, year_from, year_to, escalation) = line;
    Flow {
        kind: kind.to_owned(),
        mode: mode.to_owned(),
        amount: wide(amount),
        year_from,
        year_to,
        escalation: wide(escalation),
    }
}

/// Revenue, operating cost, net flow, NPV, IRR, payback, benefit to cost, yield.
fn figures(lines: &[(&str, &str, &str, i32, i32, &str)], horizon: i32, rate: Option<&str>) -> Vec<String> {
    let lines: Vec<Flow> = lines.iter().map(|line| flow(*line)).collect();
    let found = Figures::of(&lines, horizon, rate.map(wide).as_ref()).unwrap();
    let or_none = |text: Option<String>| text.unwrap_or_else(|| "None".to_owned());
    vec![
        money(&found.revenue).unwrap(),
        money(&found.operating_cost).unwrap(),
        money(&total(&found.flows, USUAL)).unwrap(),
        or_none(ratio(found.npv.as_ref(), 2).unwrap()),
        or_none(ratio(found.irr_pct.as_ref(), 2).unwrap()),
        or_none(found.payback_year.map(|year| year.to_string())),
        or_none(ratio(found.benefit_cost_ratio.as_ref(), 4).unwrap()),
        or_none(ratio(found.yield_on_cost_pct.as_ref(), 2).unwrap()),
    ]
}

#[test]
fn figures_as_python_has_them() {
    let office = [
        ("investment", "total", "1000000.0000", 0, 2, "0.0000"),
        ("revenue", "per_year", "150000.0000", 2, 20, "2.5000"),
        ("operating_cost", "per_year", "31234.5678", 2, 20, "3.1250"),
        ("residual", "total", "400000.0000", 20, 20, "0.0000"),
    ];
    assert_eq!(
        figures(&office, 20, Some("5.5000")),
        [
            "3591901.113895007784472146998",
            "793991.2196106396338494281694",
            "2197909.894284368150622718827",
            "750352.40",
            "12.68",
            "9",
            "1.5412",
            "17.96"
        ]
    );
    let thirds =
        [("investment", "total", "100.0000", 0, 2, "0.0000"), ("revenue", "total", "100.0001", 1, 7, "0.0000")];
    assert_eq!(
        figures(&thirds, 5, Some("0.0000")),
        ["100.0001", "0.00", "-28.5715", "-28.57", "-14.77", "None", "0.7143", "14.29"]
    );
    let steep =
        [("investment", "total", "5000.0000", 0, 0, "0.0000"), ("revenue", "per_year", "7.3300", 1, 100, "50.0000")];
    assert_eq!(
        figures(&steep, 30, Some("-50.0000")),
        [
            "5960186862666255365.584120513",
            "0.00",
            "2806055.868354080710560083389",
            "1509181998248769.84",
            "26.65",
            "15",
            "301836399650.7540",
            "18740.47"
        ]
    );
}

#[test]
fn what_cannot_be_computed_is_nothing() {
    let falling =
        [("investment", "total", "5000.0000", 0, 1, "0.0000"), ("revenue", "per_year", "4000.0000", 1, 9, "-100.0000")];
    assert_eq!(
        figures(&falling, 10, Some("-100.0000")),
        ["4000.00", "0.00", "-1000.00", "None", "-40.00", "None", "None", "0.00"]
    );
    assert_eq!(figures(&[], 2, Some("5.0000")), ["0.00", "0.00", "0.00", "0.00", "None", "None", "None", "None"]);
    let only_spent = [("investment", "total", "10.0000", 0, 0, "0.0000")];
    assert_eq!(figures(&only_spent, 3, None), ["0.00", "0.00", "-10.00", "None", "None", "None", "None", "0.00"]);
}

#[test]
fn a_line_that_grows_beyond_what_python_rounds_goes_to_python() {
    let lines = [flow(("revenue", "per_year", "7.3300", 1, 100, "1000.0000"))];
    let found = Figures::of(&lines, 30, None).unwrap();
    assert!(money(&found.revenue).is_err());
}

#[test]
fn forty_digits() {
    for (base, exponent, shown) in [
        ("1.055", 20, "2.917757490604091459286123321341563615181"),
        ("0.010001", 7, "0.000000000000010007002100350035002100070001"),
        ("0.00", 3, "0"),
        ("7", 0, "1"),
    ] {
        let found = wide(base).power(exponent, LONG);
        assert_eq!(found.minus(&wide(shown), 60).text().trim_matches(['0', '.']), "", "{base} ** {exponent}");
    }
    let divided = wide("1000").over(&wide("1.0550000003").power(9, LONG), LONG).unwrap();
    assert_eq!(divided.text(), "617.6292597154627110708916506517111420675");
    let near_one = wide("999999999999999999").over(&wide("1000000000000000001"), LONG).unwrap();
    assert_eq!(near_one.text(), "0.9999999999999999980000000000000000020000");
    assert!(Wide::whole(1).over(&wide("0.00"), LONG).is_err());
}

#[test]
fn amounts_as_they_are_shown() {
    for (value, shown) in [
        ("0", "0.00"),
        ("1500.0000", "1500.00"),
        ("0.1230", "0.123"),
        ("0.0001", "0.0001"),
        ("-12.3450", "-12.345"),
        ("1000000000", "1000000000.00"),
        ("99999999999999.9999", "99999999999999.9999"),
    ] {
        assert_eq!(money(&wide(value)).unwrap(), shown);
    }
    assert_eq!(wide("-0.004").round(2, true).unwrap().text(), "-0.00");
    assert_eq!(wide("2.345").round(2, false).unwrap().text(), "2.34");
    assert_eq!(wide("2.345").round(2, true).unwrap().text(), "2.35");
    for text in ["", ".5", "1e3", "NaN", "1.2.3"] {
        assert!(Wide::read(text).is_none(), "{text}");
    }
}

#[test]
fn only_what_the_schemas_certainly_take() {
    for (value, taken) in [
        (json!("12.3400"), true),
        (json!(12), true),
        (json!("99999999999999.9999"), true),
        (json!("100000000000000"), false),
        (json!("12.34000"), false),
        (json!(12.5), false),
        (json!("-1"), false),
        (json!(""), false),
    ] {
        assert_eq!(money_sent(&value).is_some(), taken, "{value}");
    }
    for (value, taken) in [("-100", true), ("-100.0001", false), ("1000", true), ("1000.0001", false), ("5.5", true)] {
        assert_eq!(rate_sent(&json!(value)).is_some(), taken, "{value}");
    }
    for (value, taken) in [(" 2026-02-31 ", true), ("2026-2-01", false), ("2026-02-01T", false), ("20260201  ", false)]
    {
        assert_eq!(day_sent(&json!(value)).is_some(), taken, "{value}");
    }
}

#[test]
fn cover_as_a_gate_asks_for_it() {
    let today = "2026-06-15";
    let cover = |status, start, end| Cover { status, start, end };
    let good = ["in_place", "released"];
    let standing = || cover("in_place", Some("2026-01-01"), Some("2026-06-15"));
    assert!(!backed(&[], &good, today));
    assert!(backed(&[standing()], &good, today));
    assert!(!backed(&[cover("in_place", None, Some("2026-06-14"))], &good, today));
    assert!(!backed(&[standing(), cover("expired", None, None)], &good, today));
    assert!(backed(&[standing(), cover("requested", Some("2027-01-01"), None)], &good, today));
    assert!(!backed(&[standing(), cover("requested", None, None)], &good, today));
    assert!(backed(&[cover("released", None, Some("2020-01-01"))], &good, today));
}
