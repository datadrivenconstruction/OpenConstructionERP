//! The reverse-charge rules of `data.py`; the comparison fails when the two part ways.

use serde::Serialize;

#[derive(Serialize)]
pub(crate) struct Rule {
    pub rule_code: &'static str,
    pub country_code: &'static str,
    pub name: &'static str,
    pub legal_reference: &'static str,
    pub invoice_wording: &'static str,
    pub notes: &'static str,
}

pub(crate) const RULES: [Rule; 6] = [
    Rule {
        rule_code: "GB_DRC_CONSTRUCTION",
        country_code: "GB",
        name: "VAT domestic reverse charge for building and construction services",
        legal_reference: "VAT Act 1994 section 55A",
        invoice_wording: "Reverse charge: VAT Act 1994 Section 55A applies. Customer to pay the VAT to HMRC.",
        notes: "Applies between VAT-registered businesses on specified construction services reported under the Construction Industry Scheme, and stops at the end user, who must say in writing that they are one.",
    },
    Rule {
        rule_code: "DE_13B_USTG",
        country_code: "DE",
        name: "Steuerschuldnerschaft des Leistungsempfaengers",
        legal_reference: "section 13b UStG",
        invoice_wording: "Steuerschuldnerschaft des Leistungsempfaengers (Paragraph 13b UStG).",
        notes: "Applies where the recipient of a construction service themselves supply construction services on a sustained basis. Independent of the section 48 EStG withholding: one moves the VAT, the other withholds income tax.",
    },
    Rule {
        rule_code: "ES_ISP_CONSTRUCTION",
        country_code: "ES",
        name: "Inversion del sujeto pasivo",
        legal_reference: "art. 84.Uno.2 f) Ley 37/1992",
        invoice_wording: "Inversion del sujeto pasivo (art. 84.Uno.2 f) Ley 37/1992).",
        notes: "Applies to works of construction or refurbishment of buildings carried out under a contract between the developer and the main contractor, and down the chain of subcontracts under it.",
    },
    Rule {
        rule_code: "FR_AUTOLIQUIDATION_BTP",
        country_code: "FR",
        name: "Autoliquidation de la TVA dans le batiment",
        legal_reference: "art. 283-2 nonies CGI",
        invoice_wording: "Autoliquidation - article 283-2 nonies du CGI. TVA due par le preneur.",
        notes: "Applies to construction works subcontracted by a taxable person established in France. The subcontractor invoices without VAT and the main contractor declares it.",
    },
    Rule {
        rule_code: "IE_RCT_REVERSE_CHARGE",
        country_code: "IE",
        name: "VAT reverse charge on construction services within Relevant Contracts Tax",
        legal_reference: "section 16(3) VAT Consolidation Act 2010",
        invoice_wording: "VAT on this supply to be accounted for by the Principal Contractor.",
        notes: "Applies where a subcontractor supplies construction services to a principal contractor and Relevant Contracts Tax applies to the contract, haulage excepted. The invoice shows the subcontractor's VAT number and no VAT rate or VAT amount.",
    },
    Rule {
        rule_code: "HU_FORDITOTT_ADOZAS_EPITES",
        country_code: "HU",
        name: "Fordított adózás építési-szerelési munkáknál",
        legal_reference: "Áfa tv. 142. § (1) b), 169. § n)",
        invoice_wording: "Fordított adózás",
        notes: "Applies between taxable persons registered for VAT in Hungary to construction and assembly work that creates, extends, converts or demolishes real property where that work needs a building permit, an acknowledgement procedure or a notification, which the customer confirms to the contractor in writing beforehand.",
    },
];
