//! The laws a warranty period may come from, as in `limitation.py`.

pub struct Regime {
    code: &'static str,
    pub statute: &'static str,
    pub months: i32,
}

const REGIMES: [Regime; 7] = [
    Regime { code: "de_vob_b", statute: "VOB/B § 13 Abs. 4 (Verjährung der Mängelansprüche)", months: 48 },
    Regime { code: "de_bgb", statute: "BGB § 634a Abs. 1 Nr. 2 (Verjährung der Mängelansprüche)", months: 60 },
    Regime {
        code: "eg_civil_651",
        statute: "Civil Code (Law 131/1948) Art. 651 (decennial liability)",
        months: 120,
    },
    Regime {
        code: "fr_civil_1792_6",
        statute: "Code civil art. 1792-6 (garantie de parfait achèvement)",
        months: 12,
    },
    Regime {
        code: "fr_civil_1792_3",
        statute: "Code civil art. 1792-3 (garantie biennale de bon fonctionnement)",
        months: 24,
    },
    Regime {
        code: "fr_civil_1792",
        statute: "Code civil art. 1792 and 1792-4-1 (responsabilité décennale)",
        months: 120,
    },
    Regime {
        code: "sa_sbc_decennial",
        statute: "Saudi Building Code Application Law (Royal Decree M/43 of 1438H), Art. 29",
        months: 120,
    },
];

pub fn find(code: Option<&str>) -> Option<&'static Regime> {
    REGIMES.iter().find(|regime| Some(regime.code) == code)
}

pub fn codes() -> Vec<&'static str> {
    REGIMES.iter().map(|regime| regime.code).collect()
}

pub fn months() -> Vec<i32> {
    REGIMES.iter().map(|regime| regime.months).collect()
}
