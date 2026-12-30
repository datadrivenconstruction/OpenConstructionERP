//! The one OGC document that does not name the address it was asked at.

use oe_core::{Ctx, Outcome, Principal, Reply, Stop};
use serde::Serialize;

#[derive(Serialize)]
struct Conformance {
    #[serde(rename = "conformsTo")]
    conforms_to: [&'static str; 5],
}

pub(crate) async fn conformance(ctx: Ctx, _: Principal) -> Outcome {
    if let Some(format) = ctx.query("f")
        && !["json", "geojson", "application/json"].contains(&format.to_lowercase().as_str())
    {
        return Err(Stop::Forward("a format Python refuses"));
    }
    Reply::json(&Conformance {
        conforms_to: [
            "http://www.opengis.net/spec/ogcapi-common-1/1.0/conf/core",
            "http://www.opengis.net/spec/ogcapi-common-2/1.0/conf/collections",
            "http://www.opengis.net/spec/ogcapi-features-1/1.0/conf/core",
            "http://www.opengis.net/spec/ogcapi-features-1/1.0/conf/oas30",
            "http://www.opengis.net/spec/ogcapi-features-1/1.0/conf/geojson",
        ],
    })
}
