"""Written by rust/port.py."""

from kit import written

ROWS, CASES = written(r"""
{
 "rows": {
  "oe_cc_acceptance_criterion": [
   {
    "project_id": "{shared}",
    "code": "0ü code shared",
    "title": "0ü title shared",
    "description": "0ü description shared",
    "standard_ref": "0ü standard_ref shared",
    "discipline": "0ü discipline shared",
    "category": "0ü category shared",
    "characteristic": "0ü characteristic shared",
    "method": "0ü method shared",
    "unit": "0ü unit shared",
    "acceptance_rule": "text",
    "nominal_value": "0ü nominal_value shared",
    "tolerance_lower": "0ü tolerance_lower shared",
    "tolerance_upper": "0ü tolerance_upper shared",
    "is_active": true,
    "created_by": "0ü created_by shared",
    "metadata": "{}",
    "id": "67bc3329-ad1a-5359-a6ad-d26199b042a0",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "code": "1ü code shared",
    "title": "1ü title shared",
    "description": null,
    "standard_ref": null,
    "discipline": null,
    "category": null,
    "characteristic": null,
    "method": null,
    "unit": null,
    "acceptance_rule": "text",
    "nominal_value": null,
    "tolerance_lower": null,
    "tolerance_upper": null,
    "is_active": false,
    "created_by": null,
    "metadata": "{}",
    "id": "2366c8c5-1775-5636-a69e-db9ad387dbfd",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "code": "2ü code shared",
    "title": "2ü title shared",
    "description": "",
    "standard_ref": "",
    "discipline": "",
    "category": "",
    "characteristic": "",
    "method": "",
    "unit": "",
    "acceptance_rule": "text",
    "nominal_value": "",
    "tolerance_lower": "",
    "tolerance_upper": "",
    "is_active": true,
    "created_by": "",
    "metadata": "{}",
    "id": "80fd4913-d66b-5266-ac6c-91c40c34dad1",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "code": "3ü code shared",
    "title": "3ü title shared",
    "description": "3ü description shared",
    "standard_ref": "3ü standard_ref shared",
    "discipline": "3ü discipline shared",
    "category": "3ü category shared",
    "characteristic": "3ü characteristic shared",
    "method": "3ü method shared",
    "unit": "3ü unit shared",
    "acceptance_rule": "3ü acceptance_rule s",
    "nominal_value": "3ü nominal_value shared",
    "tolerance_lower": "3ü tolerance_lower shared",
    "tolerance_upper": "3ü tolerance_upper shared",
    "is_active": false,
    "created_by": "3ü created_by shared",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "ad46a780-6940-5ee4-b32a-7daa7e89b396",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "code": "4ü code shared",
    "title": "4ü title shared",
    "description": "4ü description shared",
    "standard_ref": "4ü standard_ref shared",
    "discipline": "4ü discipline shared",
    "category": "4ü category shared",
    "characteristic": "4ü characteristic shared",
    "method": "4ü method shared",
    "unit": "4ü unit shared",
    "acceptance_rule": "4ü acceptance_rule s",
    "nominal_value": "4ü nominal_value shared",
    "tolerance_lower": "4ü tolerance_lower shared",
    "tolerance_upper": "4ü tolerance_upper shared",
    "is_active": true,
    "created_by": "4ü created_by shared",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "02403041-1748-5bed-9845-94c518816a37",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "code": "0ü code own",
    "title": "0ü title own",
    "description": "0ü description own",
    "standard_ref": "0ü standard_ref own",
    "discipline": "0ü discipline own",
    "category": "0ü category own",
    "characteristic": "0ü characteristic own",
    "method": "0ü method own",
    "unit": "0ü unit own",
    "acceptance_rule": "text",
    "nominal_value": "0ü nominal_value own",
    "tolerance_lower": "0ü tolerance_lower own",
    "tolerance_upper": "0ü tolerance_upper own",
    "is_active": true,
    "created_by": "0ü created_by own",
    "metadata": "{}",
    "id": "0fd812ed-0bb3-560c-a18b-b6c18a870567",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "code": "1ü code own",
    "title": "1ü title own",
    "description": null,
    "standard_ref": null,
    "discipline": null,
    "category": null,
    "characteristic": null,
    "method": null,
    "unit": null,
    "acceptance_rule": "text",
    "nominal_value": null,
    "tolerance_lower": null,
    "tolerance_upper": null,
    "is_active": false,
    "created_by": null,
    "metadata": "{}",
    "id": "8a1a0b9f-8445-5d72-9e4c-bd84c034bdc5",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "code": "2ü code own",
    "title": "2ü title own",
    "description": "",
    "standard_ref": "",
    "discipline": "",
    "category": "",
    "characteristic": "",
    "method": "",
    "unit": "",
    "acceptance_rule": "text",
    "nominal_value": "",
    "tolerance_lower": "",
    "tolerance_upper": "",
    "is_active": true,
    "created_by": "",
    "metadata": "{}",
    "id": "226b8309-cc72-555c-b938-184216723590",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "code": "3ü code own",
    "title": "3ü title own",
    "description": "3ü description own",
    "standard_ref": "3ü standard_ref own",
    "discipline": "3ü discipline own",
    "category": "3ü category own",
    "characteristic": "3ü characteristic own",
    "method": "3ü method own",
    "unit": "3ü unit own",
    "acceptance_rule": "3ü acceptance_rule o",
    "nominal_value": "3ü nominal_value own",
    "tolerance_lower": "3ü tolerance_lower own",
    "tolerance_upper": "3ü tolerance_upper own",
    "is_active": false,
    "created_by": "3ü created_by own",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "8fc9b12f-6e78-504a-83b5-affd3da32363",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{own}",
    "code": "4ü code own",
    "title": "4ü title own",
    "description": "4ü description own",
    "standard_ref": "4ü standard_ref own",
    "discipline": "4ü discipline own",
    "category": "4ü category own",
    "characteristic": "4ü characteristic own",
    "method": "4ü method own",
    "unit": "4ü unit own",
    "acceptance_rule": "4ü acceptance_rule o",
    "nominal_value": "4ü nominal_value own",
    "tolerance_lower": "4ü tolerance_lower own",
    "tolerance_upper": "4ü tolerance_upper own",
    "is_active": true,
    "created_by": "4ü created_by own",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "f840f3b5-8451-5571-826d-18a8b220bfe6",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "code": "0ü code foreign",
    "title": "0ü title foreign",
    "description": "0ü description foreign",
    "standard_ref": "0ü standard_ref foreign",
    "discipline": "0ü discipline foreign",
    "category": "0ü category foreign",
    "characteristic": "0ü characteristic foreign",
    "method": "0ü method foreign",
    "unit": "0ü unit foreign",
    "acceptance_rule": "text",
    "nominal_value": "0ü nominal_value foreign",
    "tolerance_lower": "0ü tolerance_lower foreign",
    "tolerance_upper": "0ü tolerance_upper foreign",
    "is_active": true,
    "created_by": "0ü created_by foreign",
    "metadata": "{}",
    "id": "0844cdde-81a6-5d2b-b0c2-975d1bee83c1",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "code": "1ü code foreign",
    "title": "1ü title foreign",
    "description": null,
    "standard_ref": null,
    "discipline": null,
    "category": null,
    "characteristic": null,
    "method": null,
    "unit": null,
    "acceptance_rule": "text",
    "nominal_value": null,
    "tolerance_lower": null,
    "tolerance_upper": null,
    "is_active": false,
    "created_by": null,
    "metadata": "{}",
    "id": "3e31a4a2-9308-5d89-9670-bed7d0592a1e",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "code": "2ü code foreign",
    "title": "2ü title foreign",
    "description": "",
    "standard_ref": "",
    "discipline": "",
    "category": "",
    "characteristic": "",
    "method": "",
    "unit": "",
    "acceptance_rule": "text",
    "nominal_value": "",
    "tolerance_lower": "",
    "tolerance_upper": "",
    "is_active": true,
    "created_by": "",
    "metadata": "{}",
    "id": "10bbbb0a-c1c7-5afd-88da-e899e6175968",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "code": "3ü code foreign",
    "title": "3ü title foreign",
    "description": "3ü description foreign",
    "standard_ref": "3ü standard_ref foreign",
    "discipline": "3ü discipline foreign",
    "category": "3ü category foreign",
    "characteristic": "3ü characteristic foreign",
    "method": "3ü method foreign",
    "unit": "3ü unit foreign",
    "acceptance_rule": "3ü acceptance_rule f",
    "nominal_value": "3ü nominal_value foreign",
    "tolerance_lower": "3ü tolerance_lower foreign",
    "tolerance_upper": "3ü tolerance_upper foreign",
    "is_active": false,
    "created_by": "3ü created_by foreign",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "a9f36ffa-4cc4-51ae-8c85-8a0b4c02db69",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "code": "4ü code foreign",
    "title": "4ü title foreign",
    "description": "4ü description foreign",
    "standard_ref": "4ü standard_ref foreign",
    "discipline": "4ü discipline foreign",
    "category": "4ü category foreign",
    "characteristic": "4ü characteristic foreign",
    "method": "4ü method foreign",
    "unit": "4ü unit foreign",
    "acceptance_rule": "4ü acceptance_rule f",
    "nominal_value": "4ü nominal_value foreign",
    "tolerance_lower": "4ü tolerance_lower foreign",
    "tolerance_upper": "4ü tolerance_upper foreign",
    "is_active": true,
    "created_by": "4ü created_by foreign",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "bb320e2c-e477-5f76-88ce-c0270ea3febf",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "code": "0ü code archived",
    "title": "0ü title archived",
    "description": "0ü description archived",
    "standard_ref": "0ü standard_ref archived",
    "discipline": "0ü discipline archived",
    "category": "0ü category archived",
    "characteristic": "0ü characteristic archived",
    "method": "0ü method archived",
    "unit": "0ü unit archived",
    "acceptance_rule": "text",
    "nominal_value": "0ü nominal_value archived",
    "tolerance_lower": "0ü tolerance_lower archived",
    "tolerance_upper": "0ü tolerance_upper archived",
    "is_active": true,
    "created_by": "0ü created_by archived",
    "metadata": "{}",
    "id": "95357d59-5d0d-50b4-8b98-f60f9ca5291c",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "code": "1ü code archived",
    "title": "1ü title archived",
    "description": null,
    "standard_ref": null,
    "discipline": null,
    "category": null,
    "characteristic": null,
    "method": null,
    "unit": null,
    "acceptance_rule": "text",
    "nominal_value": null,
    "tolerance_lower": null,
    "tolerance_upper": null,
    "is_active": false,
    "created_by": null,
    "metadata": "{}",
    "id": "dd383e1c-88e1-5c37-8a38-dd476745d243",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "code": "2ü code archived",
    "title": "2ü title archived",
    "description": "",
    "standard_ref": "",
    "discipline": "",
    "category": "",
    "characteristic": "",
    "method": "",
    "unit": "",
    "acceptance_rule": "text",
    "nominal_value": "",
    "tolerance_lower": "",
    "tolerance_upper": "",
    "is_active": true,
    "created_by": "",
    "metadata": "{}",
    "id": "6d4ecc0c-f4b6-5ec3-80a6-bc6ffedd0e97",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "code": "3ü code archived",
    "title": "3ü title archived",
    "description": "3ü description archived",
    "standard_ref": "3ü standard_ref archived",
    "discipline": "3ü discipline archived",
    "category": "3ü category archived",
    "characteristic": "3ü characteristic archived",
    "method": "3ü method archived",
    "unit": "3ü unit archived",
    "acceptance_rule": "3ü acceptance_rule a",
    "nominal_value": "3ü nominal_value archived",
    "tolerance_lower": "3ü tolerance_lower archived",
    "tolerance_upper": "3ü tolerance_upper archived",
    "is_active": false,
    "created_by": "3ü created_by archived",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "3411301a-6552-58b2-a8a2-6c6be2e53050",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "code": "4ü code archived",
    "title": "4ü title archived",
    "description": "4ü description archived",
    "standard_ref": "4ü standard_ref archived",
    "discipline": "4ü discipline archived",
    "category": "4ü category archived",
    "characteristic": "4ü characteristic archived",
    "method": "4ü method archived",
    "unit": "4ü unit archived",
    "acceptance_rule": "4ü acceptance_rule a",
    "nominal_value": "4ü nominal_value archived",
    "tolerance_lower": "4ü tolerance_lower archived",
    "tolerance_upper": "4ü tolerance_upper archived",
    "is_active": true,
    "created_by": "4ü created_by archived",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "e65c5b37-0562-5c3d-b875-77f349378b8f",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_cc_hold_gate": [
   {
    "project_id": "{shared}",
    "gate_number": "0ü gate_number share",
    "point_type": "hold",
    "title": "0ü title shared",
    "description": "0ü description shared",
    "required_party_role": "qa",
    "inspection_id": "0ü inspection_id shared",
    "criterion_id": "0ü criterion_id shared",
    "attached_kind": "0ü attached_kind sha",
    "attached_id": "0ü attached_id shared",
    "package_ref": "0ü package_ref shared",
    "blocks_progress": true,
    "status": "pending",
    "released_by": "0ü released_by shared",
    "released_party_role": "0ü release",
    "released_at": "0ü released_at shared",
    "release_justification": "0ü release_justification shared",
    "release_signature_ip": "0ü release_signature_ip shared",
    "release_signature_sha256": "0ü release_signature_sha256 shared",
    "waived_by": "0ü waived_by shared",
    "waived_reason": "0ü waived_reason shared",
    "approval_instance_id": "0ü approval_instance_id shared",
    "created_by": "0ü created_by shared",
    "metadata": "{}",
    "id": "9c8a9163-7da5-576f-8c14-3287d0a62e63",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "gate_number": "1ü gate_number share",
    "point_type": "hold",
    "title": "1ü title shared",
    "description": null,
    "required_party_role": "qa",
    "inspection_id": null,
    "criterion_id": null,
    "attached_kind": null,
    "attached_id": null,
    "package_ref": null,
    "blocks_progress": false,
    "status": "pending",
    "released_by": null,
    "released_party_role": null,
    "released_at": null,
    "release_justification": null,
    "release_signature_ip": null,
    "release_signature_sha256": null,
    "waived_by": null,
    "waived_reason": null,
    "approval_instance_id": null,
    "created_by": null,
    "metadata": "{}",
    "id": "bdda5f18-a8cc-54e5-8394-e48c2c468830",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "gate_number": "2ü gate_number share",
    "point_type": "hold",
    "title": "2ü title shared",
    "description": "",
    "required_party_role": "qa",
    "inspection_id": "",
    "criterion_id": "",
    "attached_kind": "",
    "attached_id": "",
    "package_ref": "",
    "blocks_progress": true,
    "status": "pending",
    "released_by": "",
    "released_party_role": "",
    "released_at": "",
    "release_justification": "",
    "release_signature_ip": "",
    "release_signature_sha256": "",
    "waived_by": "",
    "waived_reason": "",
    "approval_instance_id": "",
    "created_by": "",
    "metadata": "{}",
    "id": "0529acbc-4c6b-5611-9057-099a20b62ef4",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "gate_number": "3ü gate_number share",
    "point_type": "3ü point_type shared",
    "title": "3ü title shared",
    "description": "3ü description shared",
    "required_party_role": "3ü require",
    "inspection_id": "3ü inspection_id shared",
    "criterion_id": "3ü criterion_id shared",
    "attached_kind": "3ü attached_kind sha",
    "attached_id": "3ü attached_id shared",
    "package_ref": "3ü package_ref shared",
    "blocks_progress": false,
    "status": "3ü status shared",
    "released_by": "3ü released_by shared",
    "released_party_role": "3ü release",
    "released_at": "3ü released_at shared",
    "release_justification": "3ü release_justification shared",
    "release_signature_ip": "3ü release_signature_ip shared",
    "release_signature_sha256": "3ü release_signature_sha256 shared",
    "waived_by": "3ü waived_by shared",
    "waived_reason": "3ü waived_reason shared",
    "approval_instance_id": "3ü approval_instance_id shared",
    "created_by": "3ü created_by shared",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "e454496f-dc26-56f2-9e6c-c25633737971",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "gate_number": "4ü gate_number share",
    "point_type": "4ü point_type shared",
    "title": "4ü title shared",
    "description": "4ü description shared",
    "required_party_role": "4ü require",
    "inspection_id": "4ü inspection_id shared",
    "criterion_id": "4ü criterion_id shared",
    "attached_kind": "4ü attached_kind sha",
    "attached_id": "4ü attached_id shared",
    "package_ref": "4ü package_ref shared",
    "blocks_progress": true,
    "status": "4ü status shared",
    "released_by": "4ü released_by shared",
    "released_party_role": "4ü release",
    "released_at": "4ü released_at shared",
    "release_justification": "4ü release_justification shared",
    "release_signature_ip": "4ü release_signature_ip shared",
    "release_signature_sha256": "4ü release_signature_sha256 shared",
    "waived_by": "4ü waived_by shared",
    "waived_reason": "4ü waived_reason shared",
    "approval_instance_id": "4ü approval_instance_id shared",
    "created_by": "4ü created_by shared",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "c744ae11-5e63-5de5-b183-1d8e680b2a07",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "gate_number": "0ü gate_number own",
    "point_type": "hold",
    "title": "0ü title own",
    "description": "0ü description own",
    "required_party_role": "qa",
    "inspection_id": "0ü inspection_id own",
    "criterion_id": "0ü criterion_id own",
    "attached_kind": "0ü attached_kind own",
    "attached_id": "0ü attached_id own",
    "package_ref": "0ü package_ref own",
    "blocks_progress": true,
    "status": "pending",
    "released_by": "0ü released_by own",
    "released_party_role": "0ü release",
    "released_at": "0ü released_at own",
    "release_justification": "0ü release_justification own",
    "release_signature_ip": "0ü release_signature_ip own",
    "release_signature_sha256": "0ü release_signature_sha256 own",
    "waived_by": "0ü waived_by own",
    "waived_reason": "0ü waived_reason own",
    "approval_instance_id": "0ü approval_instance_id own",
    "created_by": "0ü created_by own",
    "metadata": "{}",
    "id": "4145e0bf-e5be-5c73-9811-34d897aa8fdb",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "gate_number": "1ü gate_number own",
    "point_type": "hold",
    "title": "1ü title own",
    "description": null,
    "required_party_role": "qa",
    "inspection_id": null,
    "criterion_id": null,
    "attached_kind": null,
    "attached_id": null,
    "package_ref": null,
    "blocks_progress": false,
    "status": "pending",
    "released_by": null,
    "released_party_role": null,
    "released_at": null,
    "release_justification": null,
    "release_signature_ip": null,
    "release_signature_sha256": null,
    "waived_by": null,
    "waived_reason": null,
    "approval_instance_id": null,
    "created_by": null,
    "metadata": "{}",
    "id": "92f4ae64-95c8-5931-a4d7-521cd3f52949",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "gate_number": "2ü gate_number own",
    "point_type": "hold",
    "title": "2ü title own",
    "description": "",
    "required_party_role": "qa",
    "inspection_id": "",
    "criterion_id": "",
    "attached_kind": "",
    "attached_id": "",
    "package_ref": "",
    "blocks_progress": true,
    "status": "pending",
    "released_by": "",
    "released_party_role": "",
    "released_at": "",
    "release_justification": "",
    "release_signature_ip": "",
    "release_signature_sha256": "",
    "waived_by": "",
    "waived_reason": "",
    "approval_instance_id": "",
    "created_by": "",
    "metadata": "{}",
    "id": "3b76ba2f-65a3-5e61-b90c-16ae24736db3",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "gate_number": "3ü gate_number own",
    "point_type": "3ü point_type own",
    "title": "3ü title own",
    "description": "3ü description own",
    "required_party_role": "3ü require",
    "inspection_id": "3ü inspection_id own",
    "criterion_id": "3ü criterion_id own",
    "attached_kind": "3ü attached_kind own",
    "attached_id": "3ü attached_id own",
    "package_ref": "3ü package_ref own",
    "blocks_progress": false,
    "status": "3ü status own",
    "released_by": "3ü released_by own",
    "released_party_role": "3ü release",
    "released_at": "3ü released_at own",
    "release_justification": "3ü release_justification own",
    "release_signature_ip": "3ü release_signature_ip own",
    "release_signature_sha256": "3ü release_signature_sha256 own",
    "waived_by": "3ü waived_by own",
    "waived_reason": "3ü waived_reason own",
    "approval_instance_id": "3ü approval_instance_id own",
    "created_by": "3ü created_by own",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "3dfddaef-d962-5426-b412-78b9a00378ba",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{own}",
    "gate_number": "4ü gate_number own",
    "point_type": "4ü point_type own",
    "title": "4ü title own",
    "description": "4ü description own",
    "required_party_role": "4ü require",
    "inspection_id": "4ü inspection_id own",
    "criterion_id": "4ü criterion_id own",
    "attached_kind": "4ü attached_kind own",
    "attached_id": "4ü attached_id own",
    "package_ref": "4ü package_ref own",
    "blocks_progress": true,
    "status": "4ü status own",
    "released_by": "4ü released_by own",
    "released_party_role": "4ü release",
    "released_at": "4ü released_at own",
    "release_justification": "4ü release_justification own",
    "release_signature_ip": "4ü release_signature_ip own",
    "release_signature_sha256": "4ü release_signature_sha256 own",
    "waived_by": "4ü waived_by own",
    "waived_reason": "4ü waived_reason own",
    "approval_instance_id": "4ü approval_instance_id own",
    "created_by": "4ü created_by own",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "a2ecdf3a-64b6-5fcd-9a3f-51a8b946e7a6",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "gate_number": "0ü gate_number forei",
    "point_type": "hold",
    "title": "0ü title foreign",
    "description": "0ü description foreign",
    "required_party_role": "qa",
    "inspection_id": "0ü inspection_id foreign",
    "criterion_id": "0ü criterion_id foreign",
    "attached_kind": "0ü attached_kind for",
    "attached_id": "0ü attached_id foreign",
    "package_ref": "0ü package_ref foreign",
    "blocks_progress": true,
    "status": "pending",
    "released_by": "0ü released_by foreign",
    "released_party_role": "0ü release",
    "released_at": "0ü released_at foreign",
    "release_justification": "0ü release_justification foreign",
    "release_signature_ip": "0ü release_signature_ip foreign",
    "release_signature_sha256": "0ü release_signature_sha256 foreign",
    "waived_by": "0ü waived_by foreign",
    "waived_reason": "0ü waived_reason foreign",
    "approval_instance_id": "0ü approval_instance_id foreign",
    "created_by": "0ü created_by foreign",
    "metadata": "{}",
    "id": "9805b0ca-713e-5713-b1c5-073df19e8002",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "gate_number": "1ü gate_number forei",
    "point_type": "hold",
    "title": "1ü title foreign",
    "description": null,
    "required_party_role": "qa",
    "inspection_id": null,
    "criterion_id": null,
    "attached_kind": null,
    "attached_id": null,
    "package_ref": null,
    "blocks_progress": false,
    "status": "pending",
    "released_by": null,
    "released_party_role": null,
    "released_at": null,
    "release_justification": null,
    "release_signature_ip": null,
    "release_signature_sha256": null,
    "waived_by": null,
    "waived_reason": null,
    "approval_instance_id": null,
    "created_by": null,
    "metadata": "{}",
    "id": "437b7391-0846-5336-a08f-24021033dc9c",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "gate_number": "2ü gate_number forei",
    "point_type": "hold",
    "title": "2ü title foreign",
    "description": "",
    "required_party_role": "qa",
    "inspection_id": "",
    "criterion_id": "",
    "attached_kind": "",
    "attached_id": "",
    "package_ref": "",
    "blocks_progress": true,
    "status": "pending",
    "released_by": "",
    "released_party_role": "",
    "released_at": "",
    "release_justification": "",
    "release_signature_ip": "",
    "release_signature_sha256": "",
    "waived_by": "",
    "waived_reason": "",
    "approval_instance_id": "",
    "created_by": "",
    "metadata": "{}",
    "id": "ddc18566-4f08-5b71-85cd-17bed12bd27a",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "gate_number": "3ü gate_number forei",
    "point_type": "3ü point_type foreig",
    "title": "3ü title foreign",
    "description": "3ü description foreign",
    "required_party_role": "3ü require",
    "inspection_id": "3ü inspection_id foreign",
    "criterion_id": "3ü criterion_id foreign",
    "attached_kind": "3ü attached_kind for",
    "attached_id": "3ü attached_id foreign",
    "package_ref": "3ü package_ref foreign",
    "blocks_progress": false,
    "status": "3ü status foreign",
    "released_by": "3ü released_by foreign",
    "released_party_role": "3ü release",
    "released_at": "3ü released_at foreign",
    "release_justification": "3ü release_justification foreign",
    "release_signature_ip": "3ü release_signature_ip foreign",
    "release_signature_sha256": "3ü release_signature_sha256 foreign",
    "waived_by": "3ü waived_by foreign",
    "waived_reason": "3ü waived_reason foreign",
    "approval_instance_id": "3ü approval_instance_id foreign",
    "created_by": "3ü created_by foreign",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "8b7c02a5-2a0b-5c8a-bf90-8f9a6729ed1d",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "gate_number": "4ü gate_number forei",
    "point_type": "4ü point_type foreig",
    "title": "4ü title foreign",
    "description": "4ü description foreign",
    "required_party_role": "4ü require",
    "inspection_id": "4ü inspection_id foreign",
    "criterion_id": "4ü criterion_id foreign",
    "attached_kind": "4ü attached_kind for",
    "attached_id": "4ü attached_id foreign",
    "package_ref": "4ü package_ref foreign",
    "blocks_progress": true,
    "status": "4ü status foreign",
    "released_by": "4ü released_by foreign",
    "released_party_role": "4ü release",
    "released_at": "4ü released_at foreign",
    "release_justification": "4ü release_justification foreign",
    "release_signature_ip": "4ü release_signature_ip foreign",
    "release_signature_sha256": "4ü release_signature_sha256 foreign",
    "waived_by": "4ü waived_by foreign",
    "waived_reason": "4ü waived_reason foreign",
    "approval_instance_id": "4ü approval_instance_id foreign",
    "created_by": "4ü created_by foreign",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "4f66099c-8c62-5185-8d9e-32ef7e4f34bb",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "gate_number": "0ü gate_number archi",
    "point_type": "hold",
    "title": "0ü title archived",
    "description": "0ü description archived",
    "required_party_role": "qa",
    "inspection_id": "0ü inspection_id archived",
    "criterion_id": "0ü criterion_id archived",
    "attached_kind": "0ü attached_kind arc",
    "attached_id": "0ü attached_id archived",
    "package_ref": "0ü package_ref archived",
    "blocks_progress": true,
    "status": "pending",
    "released_by": "0ü released_by archived",
    "released_party_role": "0ü release",
    "released_at": "0ü released_at archived",
    "release_justification": "0ü release_justification archived",
    "release_signature_ip": "0ü release_signature_ip archived",
    "release_signature_sha256": "0ü release_signature_sha256 archived",
    "waived_by": "0ü waived_by archived",
    "waived_reason": "0ü waived_reason archived",
    "approval_instance_id": "0ü approval_instance_id archived",
    "created_by": "0ü created_by archived",
    "metadata": "{}",
    "id": "788e577a-1021-57de-ad28-70429a93b879",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "gate_number": "1ü gate_number archi",
    "point_type": "hold",
    "title": "1ü title archived",
    "description": null,
    "required_party_role": "qa",
    "inspection_id": null,
    "criterion_id": null,
    "attached_kind": null,
    "attached_id": null,
    "package_ref": null,
    "blocks_progress": false,
    "status": "pending",
    "released_by": null,
    "released_party_role": null,
    "released_at": null,
    "release_justification": null,
    "release_signature_ip": null,
    "release_signature_sha256": null,
    "waived_by": null,
    "waived_reason": null,
    "approval_instance_id": null,
    "created_by": null,
    "metadata": "{}",
    "id": "61858c1e-6c82-53d4-9c8c-b41ff9e12586",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "gate_number": "2ü gate_number archi",
    "point_type": "hold",
    "title": "2ü title archived",
    "description": "",
    "required_party_role": "qa",
    "inspection_id": "",
    "criterion_id": "",
    "attached_kind": "",
    "attached_id": "",
    "package_ref": "",
    "blocks_progress": true,
    "status": "pending",
    "released_by": "",
    "released_party_role": "",
    "released_at": "",
    "release_justification": "",
    "release_signature_ip": "",
    "release_signature_sha256": "",
    "waived_by": "",
    "waived_reason": "",
    "approval_instance_id": "",
    "created_by": "",
    "metadata": "{}",
    "id": "6353c30f-1856-5d52-950f-d51fbbc6b9ae",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "gate_number": "3ü gate_number archi",
    "point_type": "3ü point_type archiv",
    "title": "3ü title archived",
    "description": "3ü description archived",
    "required_party_role": "3ü require",
    "inspection_id": "3ü inspection_id archived",
    "criterion_id": "3ü criterion_id archived",
    "attached_kind": "3ü attached_kind arc",
    "attached_id": "3ü attached_id archived",
    "package_ref": "3ü package_ref archived",
    "blocks_progress": false,
    "status": "3ü status archived",
    "released_by": "3ü released_by archived",
    "released_party_role": "3ü release",
    "released_at": "3ü released_at archived",
    "release_justification": "3ü release_justification archived",
    "release_signature_ip": "3ü release_signature_ip archived",
    "release_signature_sha256": "3ü release_signature_sha256 archived",
    "waived_by": "3ü waived_by archived",
    "waived_reason": "3ü waived_reason archived",
    "approval_instance_id": "3ü approval_instance_id archived",
    "created_by": "3ü created_by archived",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "9cffda93-8bd0-540e-972c-68686eefdb8d",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "gate_number": "4ü gate_number archi",
    "point_type": "4ü point_type archiv",
    "title": "4ü title archived",
    "description": "4ü description archived",
    "required_party_role": "4ü require",
    "inspection_id": "4ü inspection_id archived",
    "criterion_id": "4ü criterion_id archived",
    "attached_kind": "4ü attached_kind arc",
    "attached_id": "4ü attached_id archived",
    "package_ref": "4ü package_ref archived",
    "blocks_progress": true,
    "status": "4ü status archived",
    "released_by": "4ü released_by archived",
    "released_party_role": "4ü release",
    "released_at": "4ü released_at archived",
    "release_justification": "4ü release_justification archived",
    "release_signature_ip": "4ü release_signature_ip archived",
    "release_signature_sha256": "4ü release_signature_sha256 archived",
    "waived_by": "4ü waived_by archived",
    "waived_reason": "4ü waived_reason archived",
    "approval_instance_id": "4ü approval_instance_id archived",
    "created_by": "4ü created_by archived",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "8c7aa128-d55e-5baa-99da-684b912ca9ea",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ]
 },
 "cases": [
  {
   "name": "list_criteria: all rows",
   "path": "/api/v1/construction-control/criteria?project_id={shared}",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_criteria: offset = 0",
   "path": "/api/v1/construction-control/criteria?project_id={shared}&offset=0",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_criteria: offset = 2",
   "path": "/api/v1/construction-control/criteria?project_id={shared}&offset=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_criteria: offset = 1000",
   "path": "/api/v1/construction-control/criteria?project_id={shared}&offset=1000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_criteria: bad offset='-1'",
   "path": "/api/v1/construction-control/criteria?project_id={shared}&offset=-1",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_criteria: bad offset='x'",
   "path": "/api/v1/construction-control/criteria?project_id={shared}&offset=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_criteria: bad offset='1.5'",
   "path": "/api/v1/construction-control/criteria?project_id={shared}&offset=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_criteria: bad offset=''",
   "path": "/api/v1/construction-control/criteria?project_id={shared}&offset=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_criteria: limit = 1",
   "path": "/api/v1/construction-control/criteria?project_id={shared}&limit=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_criteria: limit = 2",
   "path": "/api/v1/construction-control/criteria?project_id={shared}&limit=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_criteria: limit = 100",
   "path": "/api/v1/construction-control/criteria?project_id={shared}&limit=100",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_criteria: bad limit='0'",
   "path": "/api/v1/construction-control/criteria?project_id={shared}&limit=0",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_criteria: bad limit='101'",
   "path": "/api/v1/construction-control/criteria?project_id={shared}&limit=101",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_criteria: bad limit='x'",
   "path": "/api/v1/construction-control/criteria?project_id={shared}&limit=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_criteria: bad limit='1.5'",
   "path": "/api/v1/construction-control/criteria?project_id={shared}&limit=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_criteria: bad limit=''",
   "path": "/api/v1/construction-control/criteria?project_id={shared}&limit=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_criteria: category = '0ü category shared'",
   "path": "/api/v1/construction-control/criteria?project_id={shared}&category=0%C3%BC%20category%20shared",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_criteria: category = 'ü'",
   "path": "/api/v1/construction-control/criteria?project_id={shared}&category=%C3%BC",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_criteria: category = 'no such text'",
   "path": "/api/v1/construction-control/criteria?project_id={shared}&category=no%20such%20text",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_criteria: category = '%'",
   "path": "/api/v1/construction-control/criteria?project_id={shared}&category=%25",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_criteria: category = ''",
   "path": "/api/v1/construction-control/criteria?project_id={shared}&category=",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_criteria: is_active on",
   "path": "/api/v1/construction-control/criteria?project_id={shared}&is_active=true",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_criteria: is_active off",
   "path": "/api/v1/construction-control/criteria?project_id={shared}&is_active=false",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_criteria: bad is_active='nothing'",
   "path": "/api/v1/construction-control/criteria?project_id={shared}&is_active=nothing",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_criteria: bad is_active=''",
   "path": "/api/v1/construction-control/criteria?project_id={shared}&is_active=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_criteria: second page of one",
   "path": "/api/v1/construction-control/criteria?project_id={shared}&limit=1&offset=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_criteria: behind the last page",
   "path": "/api/v1/construction-control/criteria?project_id={shared}&offset=100000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_criteria: an unknown parameter",
   "path": "/api/v1/construction-control/criteria?project_id={shared}&no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_criterion: row 0",
   "path": "/api/v1/construction-control/criteria/67bc3329-ad1a-5359-a6ad-d26199b042a0",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_criterion: row 1",
   "path": "/api/v1/construction-control/criteria/2366c8c5-1775-5636-a69e-db9ad387dbfd",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_criterion: row 2",
   "path": "/api/v1/construction-control/criteria/80fd4913-d66b-5266-ac6c-91c40c34dad1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_criterion: row 3",
   "path": "/api/v1/construction-control/criteria/ad46a780-6940-5ee4-b32a-7daa7e89b396",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_criterion: row 4",
   "path": "/api/v1/construction-control/criteria/02403041-1748-5bed-9845-94c518816a37",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_criterion: a row of a foreign project",
   "path": "/api/v1/construction-control/criteria/0fd812ed-0bb3-560c-a18b-b6c18a870567",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_criterion: an unknown id",
   "path": "/api/v1/construction-control/criteria/425949d0-3161-5acc-a259-3420dddc8659",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_criterion: no id",
   "path": "/api/v1/construction-control/criteria/nothing",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "get_criterion: an unknown parameter",
   "path": "/api/v1/construction-control/criteria/67bc3329-ad1a-5359-a6ad-d26199b042a0?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_gates: all rows",
   "path": "/api/v1/construction-control/gates?project_id={shared}",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_gates: offset = 0",
   "path": "/api/v1/construction-control/gates?project_id={shared}&offset=0",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_gates: offset = 2",
   "path": "/api/v1/construction-control/gates?project_id={shared}&offset=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_gates: offset = 1000",
   "path": "/api/v1/construction-control/gates?project_id={shared}&offset=1000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_gates: bad offset='-1'",
   "path": "/api/v1/construction-control/gates?project_id={shared}&offset=-1",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_gates: bad offset='x'",
   "path": "/api/v1/construction-control/gates?project_id={shared}&offset=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_gates: bad offset='1.5'",
   "path": "/api/v1/construction-control/gates?project_id={shared}&offset=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_gates: bad offset=''",
   "path": "/api/v1/construction-control/gates?project_id={shared}&offset=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_gates: limit = 1",
   "path": "/api/v1/construction-control/gates?project_id={shared}&limit=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_gates: limit = 2",
   "path": "/api/v1/construction-control/gates?project_id={shared}&limit=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_gates: limit = 100",
   "path": "/api/v1/construction-control/gates?project_id={shared}&limit=100",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_gates: bad limit='0'",
   "path": "/api/v1/construction-control/gates?project_id={shared}&limit=0",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_gates: bad limit='101'",
   "path": "/api/v1/construction-control/gates?project_id={shared}&limit=101",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_gates: bad limit='x'",
   "path": "/api/v1/construction-control/gates?project_id={shared}&limit=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_gates: bad limit='1.5'",
   "path": "/api/v1/construction-control/gates?project_id={shared}&limit=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_gates: bad limit=''",
   "path": "/api/v1/construction-control/gates?project_id={shared}&limit=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_gates: status = 'pending'",
   "path": "/api/v1/construction-control/gates?project_id={shared}&status=pending",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_gates: status = 'ü'",
   "path": "/api/v1/construction-control/gates?project_id={shared}&status=%C3%BC",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_gates: status = 'no such text'",
   "path": "/api/v1/construction-control/gates?project_id={shared}&status=no%20such%20text",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_gates: status = '%'",
   "path": "/api/v1/construction-control/gates?project_id={shared}&status=%25",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_gates: status = ''",
   "path": "/api/v1/construction-control/gates?project_id={shared}&status=",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_gates: point_type = 'hold'",
   "path": "/api/v1/construction-control/gates?project_id={shared}&point_type=hold",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_gates: point_type = 'ü'",
   "path": "/api/v1/construction-control/gates?project_id={shared}&point_type=%C3%BC",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_gates: point_type = 'no such text'",
   "path": "/api/v1/construction-control/gates?project_id={shared}&point_type=no%20such%20text",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_gates: point_type = '%'",
   "path": "/api/v1/construction-control/gates?project_id={shared}&point_type=%25",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_gates: point_type = ''",
   "path": "/api/v1/construction-control/gates?project_id={shared}&point_type=",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_gates: attached_kind = '0ü attached_kind sha'",
   "path": "/api/v1/construction-control/gates?project_id={shared}&attached_kind=0%C3%BC%20attached_kind%20sha",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_gates: attached_kind = 'ü'",
   "path": "/api/v1/construction-control/gates?project_id={shared}&attached_kind=%C3%BC",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_gates: attached_kind = 'no such text'",
   "path": "/api/v1/construction-control/gates?project_id={shared}&attached_kind=no%20such%20text",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_gates: attached_kind = '%'",
   "path": "/api/v1/construction-control/gates?project_id={shared}&attached_kind=%25",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_gates: attached_kind = ''",
   "path": "/api/v1/construction-control/gates?project_id={shared}&attached_kind=",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_gates: attached_id = '0ü attached_id shared'",
   "path": "/api/v1/construction-control/gates?project_id={shared}&attached_id=0%C3%BC%20attached_id%20shared",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_gates: attached_id = 'ü'",
   "path": "/api/v1/construction-control/gates?project_id={shared}&attached_id=%C3%BC",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_gates: attached_id = 'no such text'",
   "path": "/api/v1/construction-control/gates?project_id={shared}&attached_id=no%20such%20text",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_gates: attached_id = '%'",
   "path": "/api/v1/construction-control/gates?project_id={shared}&attached_id=%25",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_gates: attached_id = ''",
   "path": "/api/v1/construction-control/gates?project_id={shared}&attached_id=",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_gates: second page of one",
   "path": "/api/v1/construction-control/gates?project_id={shared}&limit=1&offset=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_gates: behind the last page",
   "path": "/api/v1/construction-control/gates?project_id={shared}&offset=100000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_gates: an unknown parameter",
   "path": "/api/v1/construction-control/gates?project_id={shared}&no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_gate: row 0",
   "path": "/api/v1/construction-control/gates/9c8a9163-7da5-576f-8c14-3287d0a62e63",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_gate: row 1",
   "path": "/api/v1/construction-control/gates/bdda5f18-a8cc-54e5-8394-e48c2c468830",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_gate: row 2",
   "path": "/api/v1/construction-control/gates/0529acbc-4c6b-5611-9057-099a20b62ef4",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_gate: row 3",
   "path": "/api/v1/construction-control/gates/e454496f-dc26-56f2-9e6c-c25633737971",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_gate: row 4",
   "path": "/api/v1/construction-control/gates/c744ae11-5e63-5de5-b183-1d8e680b2a07",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_gate: a row of a foreign project",
   "path": "/api/v1/construction-control/gates/4145e0bf-e5be-5c73-9811-34d897aa8fdb",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_gate: an unknown id",
   "path": "/api/v1/construction-control/gates/cca3af8d-227e-50f6-9d06-3fb0d5870098",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_gate: no id",
   "path": "/api/v1/construction-control/gates/nothing",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "get_gate: an unknown parameter",
   "path": "/api/v1/construction-control/gates/9c8a9163-7da5-576f-8c14-3287d0a62e63?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  }
 ]
}
""")
