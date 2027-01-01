//! What an IFC class is called and which trade it belongs to: `ifc_labels.py` and `revit_ifc_map.py`.

use std::borrow::Cow;

use oe_core::text::py_strip;

const CLASSES: [(&str, &str, &str, bool); 110] = [
    ("IfcWall", "Wall", "architectural", false),
    ("IfcWallStandardCase", "Wall", "architectural", false),
    ("IfcCurtainWall", "Curtain wall", "architectural", false),
    ("IfcDoor", "Door", "architectural", false),
    ("IfcWindow", "Window", "architectural", false),
    ("IfcRoof", "Roof", "architectural", false),
    ("IfcSlab", "Slab", "architectural", false),
    ("IfcStair", "Stair", "architectural", false),
    ("IfcStairFlight", "Stair flight", "architectural", false),
    ("IfcRamp", "Ramp", "architectural", false),
    ("IfcRampFlight", "Ramp flight", "architectural", false),
    ("IfcRailing", "Railing", "architectural", false),
    ("IfcCovering", "Covering", "architectural", false),
    ("IfcShadingDevice", "Shading device", "architectural", false),
    ("IfcChimney", "Chimney", "architectural", false),
    ("IfcFurniture", "Furniture", "architectural", false),
    ("IfcFurnishingElement", "Furnishing", "architectural", false),
    ("IfcSystemFurnitureElement", "System furniture", "architectural", false),
    ("IfcBeam", "Beam", "structural", false),
    ("IfcBeamStandardCase", "Beam", "structural", false),
    ("IfcColumn", "Column", "structural", false),
    ("IfcColumnStandardCase", "Column", "structural", false),
    ("IfcFooting", "Footing", "structural", false),
    ("IfcPile", "Pile", "structural", false),
    ("IfcMember", "Structural member", "structural", false),
    ("IfcPlate", "Structural plate", "structural", false),
    ("IfcReinforcingBar", "Rebar", "structural", false),
    ("IfcReinforcingMesh", "Reinforcing mesh", "structural", false),
    ("IfcTendon", "Tendon", "structural", false),
    ("IfcTendonAnchor", "Tendon anchor", "structural", false),
    ("IfcStructuralCurveMember", "Curve member", "structural", false),
    ("IfcStructuralSurfaceMember", "Surface member", "structural", false),
    ("IfcAirTerminal", "Air terminal", "mep", false),
    ("IfcAirTerminalBox", "Air terminal box", "mep", false),
    ("IfcDuctSegment", "Duct", "mep", false),
    ("IfcDuctFitting", "Duct fitting", "mep", false),
    ("IfcDuctSilencer", "Duct silencer", "mep", false),
    ("IfcDamper", "Damper", "mep", false),
    ("IfcFan", "Fan", "mep", false),
    ("IfcChiller", "Chiller", "mep", false),
    ("IfcBoiler", "Boiler", "mep", false),
    ("IfcCoolingTower", "Cooling tower", "mep", false),
    ("IfcAirToAirHeatRecovery", "Heat recovery", "mep", false),
    ("IfcCoil", "Coil", "mep", false),
    ("IfcUnitaryEquipment", "Unitary equipment", "mep", false),
    ("IfcSpaceHeater", "Space heater", "mep", false),
    ("IfcPipeSegment", "Pipe", "mep", false),
    ("IfcPipeFitting", "Pipe fitting", "mep", false),
    ("IfcSanitaryTerminal", "Sanitary terminal", "mep", false),
    ("IfcValve", "Valve", "mep", false),
    ("IfcPump", "Pump", "mep", false),
    ("IfcTank", "Tank", "mep", false),
    ("IfcWasteTerminal", "Waste terminal", "mep", false),
    ("IfcInterceptor", "Interceptor", "mep", false),
    ("IfcStackTerminal", "Stack terminal", "mep", false),
    ("IfcCableSegment", "Cable", "mep", false),
    ("IfcCableCarrierSegment", "Cable tray", "mep", false),
    ("IfcCableCarrierFitting", "Cable tray fitting", "mep", false),
    ("IfcCableFitting", "Cable fitting", "mep", false),
    ("IfcLightFixture", "Light fixture", "mep", false),
    ("IfcSwitchingDevice", "Switch", "mep", false),
    ("IfcOutlet", "Outlet", "mep", false),
    ("IfcElectricDistributionBoard", "Distribution board", "mep", false),
    ("IfcElectricAppliance", "Electric appliance", "mep", false),
    ("IfcElectricMotor", "Electric motor", "mep", false),
    ("IfcTransformer", "Transformer", "mep", false),
    ("IfcMotorConnection", "Motor connection", "mep", false),
    ("IfcProtectiveDevice", "Protective device", "mep", false),
    ("IfcFireSuppressionTerminal", "Fire suppression terminal", "mep", false),
    ("IfcAlarm", "Alarm", "mep", false),
    ("IfcSensor", "Sensor", "mep", false),
    ("IfcCommunicationsAppliance", "Comms appliance", "mep", false),
    ("IfcFlowMeter", "Flow meter", "mep", false),
    ("IfcFlowController", "Flow controller", "mep", false),
    ("IfcDistributionElement", "Distribution element", "mep", false),
    ("IfcDistributionFlowElement", "Distribution flow element", "mep", false),
    ("IfcDistributionControlElement", "Distribution control element", "mep", false),
    ("IfcEnergyConversionDevice", "Energy conversion device", "mep", false),
    ("IfcRoad", "Road", "civil", false),
    ("IfcRailway", "Railway", "civil", false),
    ("IfcBridge", "Bridge", "civil", false),
    ("IfcTunnel", "Tunnel", "civil", false),
    ("IfcPavement", "Pavement", "civil", false),
    ("IfcKerb", "Kerb", "civil", false),
    ("IfcCourse", "Course", "civil", false),
    ("IfcEarthworksFill", "Earthworks fill", "civil", false),
    ("IfcEarthworksCut", "Earthworks cut", "civil", false),
    ("IfcReinforcedSoil", "Reinforced soil", "civil", false),
    ("IfcGeographicElement", "Geographic element", "civil", false),
    ("IfcAlignment", "Alignment", "civil", false),
    ("IfcRail", "Rail", "civil", false),
    ("IfcProject", "Project", "spatial", false),
    ("IfcSite", "Site", "spatial", false),
    ("IfcBuilding", "Building", "spatial", false),
    ("IfcBuildingStorey", "Storey", "spatial", false),
    ("IfcSpace", "Space", "spatial", false),
    ("IfcZone", "Zone", "spatial", false),
    ("IfcOpeningElement", "Opening void", "subtractive", true),
    ("IfcOpeningStandardCase", "Opening void", "subtractive", true),
    ("IfcVoidingFeature", "Voiding feature", "subtractive", true),
    ("IfcVirtualElement", "Virtual separator", "subtractive", true),
    ("IfcAnnotation", "Annotation", "annotation", true),
    ("IfcGrid", "Grid", "annotation", true),
    ("IfcGridAxis", "Grid axis", "annotation", true),
    ("IfcBuildingElementProxy", "Generic element (proxy)", "other", false),
    ("IfcDiscreteAccessory", "Accessory", "other", false),
    ("IfcMechanicalFastener", "Fastener", "other", false),
    ("IfcFastener", "Fastener", "other", false),
    ("IfcElementAssembly", "Element assembly", "other", false),
    ("IfcBuiltElement", "Built element", "other", false),
];
const CATEGORIES: [(&str, &[&str]); 25] = [
    ("IfcWall", &["walls", "wall", "basic wall", "stacked wall"]),
    (
        "IfcCurtainWall",
        &[
            "curtain wall",
            "curtain walls",
            "curtain panel",
            "curtain panels",
            "curtain wall panels",
            "curtain system",
            "curtain systems",
            "curtain wall mullions",
        ],
    ),
    ("IfcSlab", &["floors", "floor", "mass floors", "mass floor", "structural floors"]),
    ("IfcRoof", &["roofs", "roof"]),
    ("IfcCovering", &["ceilings", "ceiling"]),
    ("IfcDoor", &["doors", "door"]),
    ("IfcWindow", &["windows", "window"]),
    ("IfcStair", &["stairs", "stair"]),
    ("IfcRailing", &["railings", "railing"]),
    ("IfcRamp", &["ramps", "ramp"]),
    ("IfcColumn", &["structural columns", "structural column", "columns", "column"]),
    ("IfcBeam", &["structural framing", "framing", "beams", "beam"]),
    ("IfcFooting", &["structural foundations", "structural foundation", "foundations", "foundation"]),
    ("IfcPipeSegment", &["pipes", "pipe", "pipe segments"]),
    ("IfcSanitaryTerminal", &["plumbing fixtures", "plumbing fixture"]),
    ("IfcDuctSegment", &["ducts", "duct", "duct segments"]),
    ("IfcUnitaryEquipment", &["mechanical equipment"]),
    ("IfcCableCarrierSegment", &["cable trays", "cable tray", "conduits", "conduit"]),
    ("IfcLightFixture", &["lighting fixtures", "lighting fixture"]),
    ("IfcElectricAppliance", &["electrical fixtures", "electrical fixture"]),
    ("IfcDistributionElement", &["electrical equipment"]),
    ("IfcFurniture", &["furniture", "casework"]),
    ("IfcBuildingElementProxy", &["generic models", "generic model"]),
    ("IfcSite", &["topography"]),
    ("IfcSpace", &["parking", "rooms", "room", "areas", "area"]),
];
const WORDS: [(&[&str], &str); 18] = [
    (&["curtain"], "IfcCurtainWall"),
    (&["railing", "baluster", "handrail", "guardrail"], "IfcRailing"),
    (&["stair"], "IfcStair"),
    (&["ramp"], "IfcRamp"),
    (&["door"], "IfcDoor"),
    (&["window"], "IfcWindow"),
    (&["roof"], "IfcRoof"),
    (&["ceiling", "soffit"], "IfcCovering"),
    (&["foundation", "footing", "pile cap", "pilecap"], "IfcFooting"),
    (&["floor", "slab", "decking"], "IfcSlab"),
    (&["column", "pier"], "IfcColumn"),
    (&["beam", "framing", "joist", "truss", "girder", "purlin"], "IfcBeam"),
    (&["wall"], "IfcWall"),
    (&["duct"], "IfcDuctSegment"),
    (&["pipe", "plumbing", "sprinkler"], "IfcPipeSegment"),
    (&["conduit", "cable tray", "cabletray", "cable carrier"], "IfcCableCarrierSegment"),
    (&["lighting", "luminaire", "light fixture"], "IfcLightFixture"),
    (&["furniture", "casework", "furnishing", "millwork"], "IfcFurniture"),
];

pub struct Label<'a> {
    pub name: Cow<'a, str>,
    pub trade: &'static str,
    pub subtractive: bool,
}

fn known(class: &str) -> Option<Label<'static>> {
    let (_, name, trade, subtractive) = CLASSES.iter().find(|(key, ..)| *key == class)?;
    Some(Label { name: (*name).into(), trade, subtractive: *subtractive })
}

/// `ifc_labels.lookup`
pub fn label(class: &str) -> Label<'_> {
    let found = known(class).or_else(|| known(class_of(class)?));
    found.unwrap_or_else(|| {
        let name = class.strip_prefix("Ifc").unwrap_or(class);
        Label { name: if name.is_empty() { "Element" } else { name }.into(), trade: "other", subtractive: false }
    })
}

/// Whether the first letters of a text are these, in any case.
fn starts(text: &str, start: &str) -> bool {
    text.get(..start.len()).is_some_and(|first| first.eq_ignore_ascii_case(start))
}

/// `normalize_to_ifc_class` of a category that is no IFC class itself.
fn class_of(category: &str) -> Option<&'static str> {
    let category = py_strip(category);
    if starts(category, "ifc") {
        return CLASSES.iter().map(|(class, ..)| *class).find(|class| *class == category);
    }
    let category = if starts(category, "ost_") { &category[4..] } else { category };
    let mut spaced = String::with_capacity(category.len() + 4);
    let mut before = ' ';
    for sign in category.chars() {
        if sign.is_ascii_uppercase() && (before.is_ascii_lowercase() || before.is_ascii_digit()) {
            spaced.push(' ');
        }
        spaced.push(if sign == '_' { ' ' } else { sign });
        before = sign;
    }
    let key = spaced.split(is_space).filter(|word| !word.is_empty()).collect::<Vec<_>>().join(" ").to_lowercase();
    if key.is_empty() {
        return None;
    }
    let exact = |key: &str| CATEGORIES.iter().find(|(_, names)| names.contains(&key)).map(|(class, _)| *class);
    let other = key.strip_suffix('s').map_or_else(|| format!("{key}s"), str::to_owned);
    let by_word = || WORDS.iter().find(|(words, _)| words.iter().any(|word| key.contains(word)));
    exact(&key).or_else(|| exact(&other)).or_else(|| by_word().map(|(_, class)| *class))
}

/// What `str.split` and `\s` of Python take for a space.
pub fn is_space(sign: char) -> bool {
    sign.is_whitespace() || ('\x1c'..='\x1f').contains(&sign)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn names_as_python_does() {
        for (class, name, trade) in [
            ("IfcWallStandardCase", "Wall", "architectural"),
            ("OST_StructuralColumns", "Column", "structural"),
            ("Curtain Panels \u{dc}", "Curtain wall", "architectural"),
            ("Roof soffit", "Roof", "architectural"),
            ("walls_ext", "Wall", "architectural"),
            ("DoorSystem", "Door", "architectural"),
            ("ifcWall", "ifcWall", "other"),
            ("IfcFoo", "Foo", "other"),
            ("Ifc", "Element", "other"),
            ("BoQ", "BoQ", "other"),
            ("s", "s", "other"),
        ] {
            let found = label(class);
            assert_eq!((found.name.as_ref(), found.trade), (name, trade), "{class}");
        }
        assert!(label("IfcGrid").subtractive);
    }
}
