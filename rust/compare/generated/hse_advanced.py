"""Written by rust/port.py."""

from kit import written

ROWS, CASES = written(r"""
{
 "rows": {
  "oe_hse_advanced_audit": [
   {
    "project_id": "{shared}",
    "audit_type": "internal",
    "conducted_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "conducted_by": "{ann}",
    "score_total": {
     "decimal": "1.5"
    },
    "max_score": {
     "decimal": "1.5"
    },
    "status": "scheduled",
    "summary": "",
    "checklist_template_ref": "e4051c21-0755-5e19-be26-29b47790d0c7",
    "created_by": "0ü created_by shared",
    "id": "79da8d92-c78b-552e-b725-38a6d216665a",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "audit_type": "internal",
    "conducted_at": {
     "moment": "2026-12-02T23:00:00+00:00"
    },
    "conducted_by": null,
    "score_total": null,
    "max_score": null,
    "status": "scheduled",
    "summary": "",
    "checklist_template_ref": null,
    "created_by": null,
    "id": "ab477608-77c4-5df8-ab5e-e5c2a681951b",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "audit_type": "internal",
    "conducted_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "conducted_by": "{ann}",
    "score_total": {
     "decimal": "0"
    },
    "max_score": {
     "decimal": "0"
    },
    "status": "scheduled",
    "summary": "",
    "checklist_template_ref": "45370eb5-2550-5929-99a1-3e94e562faf7",
    "created_by": "",
    "id": "3b832206-4530-501e-b4c7-37c910ab1478",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "audit_type": "3ü audit_type shared",
    "conducted_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "conducted_by": "{ben}",
    "score_total": {
     "decimal": "999"
    },
    "max_score": {
     "decimal": "999"
    },
    "status": "3ü status shared",
    "summary": "3ü summary shared",
    "checklist_template_ref": "0169cc6a-75a4-501c-a04b-923225a8fe7f",
    "created_by": "3ü created_by shared",
    "id": "2f2b494b-eca7-5dc1-b972-2de5dd99689a",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "audit_type": "4ü audit_type shared",
    "conducted_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "conducted_by": "{ann}",
    "score_total": {
     "decimal": "-0.01"
    },
    "max_score": {
     "decimal": "-0.01"
    },
    "status": "4ü status shared",
    "summary": "4ü summary shared",
    "checklist_template_ref": "47345faa-842d-5b6d-9da5-7df086ff8c73",
    "created_by": "4ü created_by shared",
    "id": "220dcd32-5f57-5600-bf0c-27447ffabd4b",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "audit_type": "internal",
    "conducted_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "conducted_by": "{ann}",
    "score_total": {
     "decimal": "1.5"
    },
    "max_score": {
     "decimal": "1.5"
    },
    "status": "scheduled",
    "summary": "",
    "checklist_template_ref": "21a32746-0dbe-5962-b227-f34eb233d52f",
    "created_by": "0ü created_by own",
    "id": "221e8bfd-f611-5745-8fbf-1a83f2d87977",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "audit_type": "internal",
    "conducted_at": {
     "moment": "2026-12-02T23:00:00+00:00"
    },
    "conducted_by": null,
    "score_total": null,
    "max_score": null,
    "status": "scheduled",
    "summary": "",
    "checklist_template_ref": null,
    "created_by": null,
    "id": "7cd7ad69-5264-5fa7-915d-9c2c4162479c",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "audit_type": "internal",
    "conducted_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "conducted_by": "{ann}",
    "score_total": {
     "decimal": "0"
    },
    "max_score": {
     "decimal": "0"
    },
    "status": "scheduled",
    "summary": "",
    "checklist_template_ref": "25888229-6129-57e1-86f1-aa004045dab9",
    "created_by": "",
    "id": "3bff94f1-a817-5648-b055-3cb3a6570889",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "audit_type": "3ü audit_type own",
    "conducted_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "conducted_by": "{ben}",
    "score_total": {
     "decimal": "999"
    },
    "max_score": {
     "decimal": "999"
    },
    "status": "3ü status own",
    "summary": "3ü summary own",
    "checklist_template_ref": "6710dce6-6b81-5123-9707-d980f863858b",
    "created_by": "3ü created_by own",
    "id": "500d21c6-7028-517d-9420-c7eee035605c",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{own}",
    "audit_type": "4ü audit_type own",
    "conducted_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "conducted_by": "{ann}",
    "score_total": {
     "decimal": "-0.01"
    },
    "max_score": {
     "decimal": "-0.01"
    },
    "status": "4ü status own",
    "summary": "4ü summary own",
    "checklist_template_ref": "babc7238-0f4c-569b-b9aa-780c6264f635",
    "created_by": "4ü created_by own",
    "id": "5b2f5780-2854-5d7c-9d05-65cdcaa6b780",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "audit_type": "internal",
    "conducted_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "conducted_by": "{ann}",
    "score_total": {
     "decimal": "1.5"
    },
    "max_score": {
     "decimal": "1.5"
    },
    "status": "scheduled",
    "summary": "",
    "checklist_template_ref": "d8f222ec-f472-57b9-9b60-f50ee6f1ff04",
    "created_by": "0ü created_by foreign",
    "id": "c2f17555-0dd6-5080-b728-be16c151175c",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "audit_type": "internal",
    "conducted_at": {
     "moment": "2026-12-02T23:00:00+00:00"
    },
    "conducted_by": null,
    "score_total": null,
    "max_score": null,
    "status": "scheduled",
    "summary": "",
    "checklist_template_ref": null,
    "created_by": null,
    "id": "4942b152-898d-5f72-9345-ee6f6cc9c4f1",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "audit_type": "internal",
    "conducted_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "conducted_by": "{ann}",
    "score_total": {
     "decimal": "0"
    },
    "max_score": {
     "decimal": "0"
    },
    "status": "scheduled",
    "summary": "",
    "checklist_template_ref": "ccd27a2f-63b0-5d09-9333-f8034d947903",
    "created_by": "",
    "id": "551710f8-51cd-582e-b065-b29c36e2b766",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "audit_type": "3ü audit_type foreign",
    "conducted_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "conducted_by": "{ben}",
    "score_total": {
     "decimal": "999"
    },
    "max_score": {
     "decimal": "999"
    },
    "status": "3ü status foreign",
    "summary": "3ü summary foreign",
    "checklist_template_ref": "afe7404a-4f35-57e1-b8c9-36cafd0ad25c",
    "created_by": "3ü created_by foreign",
    "id": "6021f39f-cc51-556f-8f65-63256e257c65",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "audit_type": "4ü audit_type foreign",
    "conducted_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "conducted_by": "{ann}",
    "score_total": {
     "decimal": "-0.01"
    },
    "max_score": {
     "decimal": "-0.01"
    },
    "status": "4ü status foreign",
    "summary": "4ü summary foreign",
    "checklist_template_ref": "8f836995-d933-50b4-a00d-efb5f8ac5b0a",
    "created_by": "4ü created_by foreign",
    "id": "a7ada962-e79f-56c6-a2f7-2f46db795ded",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "audit_type": "internal",
    "conducted_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "conducted_by": "{ann}",
    "score_total": {
     "decimal": "1.5"
    },
    "max_score": {
     "decimal": "1.5"
    },
    "status": "scheduled",
    "summary": "",
    "checklist_template_ref": "9263f44f-1314-5d78-bc8c-60674a1585c1",
    "created_by": "0ü created_by archived",
    "id": "2c296c4b-3640-5948-b64d-28eca9219685",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "audit_type": "internal",
    "conducted_at": {
     "moment": "2026-12-02T23:00:00+00:00"
    },
    "conducted_by": null,
    "score_total": null,
    "max_score": null,
    "status": "scheduled",
    "summary": "",
    "checklist_template_ref": null,
    "created_by": null,
    "id": "f6b92fdc-b7a3-5171-838b-f347a5347d66",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "audit_type": "internal",
    "conducted_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "conducted_by": "{ann}",
    "score_total": {
     "decimal": "0"
    },
    "max_score": {
     "decimal": "0"
    },
    "status": "scheduled",
    "summary": "",
    "checklist_template_ref": "b792f961-d14b-5305-b5e7-e96c9db131b4",
    "created_by": "",
    "id": "a0ff6583-3a50-5229-8764-f8c78069651a",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "audit_type": "3ü audit_type archived",
    "conducted_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "conducted_by": "{ben}",
    "score_total": {
     "decimal": "999"
    },
    "max_score": {
     "decimal": "999"
    },
    "status": "3ü status archived",
    "summary": "3ü summary archived",
    "checklist_template_ref": "c152b87e-9ece-5550-95a8-e787348ebc9b",
    "created_by": "3ü created_by archived",
    "id": "e3893ccc-889a-5657-bd94-02b884937374",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "audit_type": "4ü audit_type archived",
    "conducted_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "conducted_by": "{ann}",
    "score_total": {
     "decimal": "-0.01"
    },
    "max_score": {
     "decimal": "-0.01"
    },
    "status": "4ü status archived",
    "summary": "4ü summary archived",
    "checklist_template_ref": "5aee3075-4c61-5927-b0b3-672a1f1e894e",
    "created_by": "4ü created_by archived",
    "id": "eba2ae2c-5c73-52b7-ba3f-63df332a330f",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_hse_advanced_capa": [
   {
    "project_id": "{shared}",
    "source_type": "0ü source_type shared",
    "source_ref": "f64c63f9-64fe-5bba-8ab0-e760dd7471af",
    "title": "0ü title shared",
    "description": "",
    "owner_user_id": "{ann}",
    "target_date": {
     "day": "2026-12-01"
    },
    "status": "open",
    "completed_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "verification_notes": "",
    "root_cause_category": "0ü root_cause_category shared",
    "five_whys": "{}",
    "effectiveness_verified_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "effectiveness_verified_by": "d3670230-a6d7-5c24-ba62-2e96ef5ec178",
    "created_by": "0ü created_by shared",
    "id": "92d66ab8-7570-5018-9b53-905f83d96ece",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "source_type": "1ü source_type shared",
    "source_ref": null,
    "title": "1ü title shared",
    "description": "",
    "owner_user_id": null,
    "target_date": {
     "day": "2026-12-02"
    },
    "status": "open",
    "completed_at": null,
    "verification_notes": "",
    "root_cause_category": null,
    "five_whys": null,
    "effectiveness_verified_at": null,
    "effectiveness_verified_by": null,
    "created_by": null,
    "id": "2b85ab2a-529d-5b1f-9dba-8ef7d6cd674d",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "source_type": "2ü source_type shared",
    "source_ref": "07270513-ec27-5e4b-bef3-90b4735f7d52",
    "title": "2ü title shared",
    "description": "",
    "owner_user_id": "{ann}",
    "target_date": {
     "day": "2026-12-03"
    },
    "status": "open",
    "completed_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "verification_notes": "",
    "root_cause_category": "",
    "five_whys": "{}",
    "effectiveness_verified_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "effectiveness_verified_by": "3642570d-c714-5af1-b005-8c3e3b36d955",
    "created_by": "",
    "id": "4765cc0e-6dc9-5b4c-9559-fb6780126907",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "source_type": "3ü source_type shared",
    "source_ref": "8a831df4-0118-55ba-9090-2de717fbcef7",
    "title": "3ü title shared",
    "description": "3ü description shared",
    "owner_user_id": "{ben}",
    "target_date": {
     "day": "2026-12-04"
    },
    "status": "3ü status shared",
    "completed_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "verification_notes": "3ü verification_notes shared",
    "root_cause_category": "3ü root_cause_category shared",
    "five_whys": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "effectiveness_verified_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "effectiveness_verified_by": "128c6b21-e7d8-5b0b-a556-a69ae1f66a7b",
    "created_by": "3ü created_by shared",
    "id": "60943712-8d03-547c-a712-d6c80bbb1b21",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "source_type": "4ü source_type shared",
    "source_ref": "48b65d2e-7809-5218-8400-dd9971f741c1",
    "title": "4ü title shared",
    "description": "4ü description shared",
    "owner_user_id": "{ann}",
    "target_date": {
     "day": "2026-12-05"
    },
    "status": "4ü status shared",
    "completed_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "verification_notes": "4ü verification_notes shared",
    "root_cause_category": "4ü root_cause_category shared",
    "five_whys": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "effectiveness_verified_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "effectiveness_verified_by": "a41f08ee-d5e4-56b6-a570-776d3fdebdec",
    "created_by": "4ü created_by shared",
    "id": "4bcb2c86-c28d-5f9b-9a57-56f11c630f3c",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "source_type": "0ü source_type own",
    "source_ref": "d26ee5d7-f469-5c99-ab05-41828fc2c1d6",
    "title": "0ü title own",
    "description": "",
    "owner_user_id": "{ann}",
    "target_date": {
     "day": "2026-12-01"
    },
    "status": "open",
    "completed_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "verification_notes": "",
    "root_cause_category": "0ü root_cause_category own",
    "five_whys": "{}",
    "effectiveness_verified_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "effectiveness_verified_by": "f684b5da-ef81-5941-8f42-5b8a14c0fb81",
    "created_by": "0ü created_by own",
    "id": "e213e4c6-fc0a-598f-9a92-1cd9425a5344",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "source_type": "1ü source_type own",
    "source_ref": null,
    "title": "1ü title own",
    "description": "",
    "owner_user_id": null,
    "target_date": {
     "day": "2026-12-02"
    },
    "status": "open",
    "completed_at": null,
    "verification_notes": "",
    "root_cause_category": null,
    "five_whys": null,
    "effectiveness_verified_at": null,
    "effectiveness_verified_by": null,
    "created_by": null,
    "id": "72cf9675-e862-51af-a09c-0a065dfbff3e",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "source_type": "2ü source_type own",
    "source_ref": "5157eaa6-e0ef-5071-8525-cd36781758bd",
    "title": "2ü title own",
    "description": "",
    "owner_user_id": "{ann}",
    "target_date": {
     "day": "2026-12-03"
    },
    "status": "open",
    "completed_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "verification_notes": "",
    "root_cause_category": "",
    "five_whys": "{}",
    "effectiveness_verified_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "effectiveness_verified_by": "de6a12e1-631f-5167-a7eb-ef2209c3e551",
    "created_by": "",
    "id": "03e2cf77-b23b-56ec-bb3d-6e7f7f2d8233",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "source_type": "3ü source_type own",
    "source_ref": "8e084de7-d93b-5882-8722-aea56469ee8b",
    "title": "3ü title own",
    "description": "3ü description own",
    "owner_user_id": "{ben}",
    "target_date": {
     "day": "2026-12-04"
    },
    "status": "3ü status own",
    "completed_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "verification_notes": "3ü verification_notes own",
    "root_cause_category": "3ü root_cause_category own",
    "five_whys": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "effectiveness_verified_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "effectiveness_verified_by": "f65f78d9-50ca-56f1-8dc6-fc5ce1352383",
    "created_by": "3ü created_by own",
    "id": "2fceb556-13b0-5a05-b6a2-8143f6f7579f",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{own}",
    "source_type": "4ü source_type own",
    "source_ref": "2a9f4c9b-b4ee-5074-a9b8-9378c8ca428a",
    "title": "4ü title own",
    "description": "4ü description own",
    "owner_user_id": "{ann}",
    "target_date": {
     "day": "2026-12-05"
    },
    "status": "4ü status own",
    "completed_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "verification_notes": "4ü verification_notes own",
    "root_cause_category": "4ü root_cause_category own",
    "five_whys": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "effectiveness_verified_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "effectiveness_verified_by": "0219da04-34a2-50bb-9091-e42e0043d0a8",
    "created_by": "4ü created_by own",
    "id": "3f9c4833-b6ee-5c25-9f0d-27a9cef67db1",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "source_type": "0ü source_type foreign",
    "source_ref": "7caf87a8-afa4-5f4a-8b80-80979b9e9d64",
    "title": "0ü title foreign",
    "description": "",
    "owner_user_id": "{ann}",
    "target_date": {
     "day": "2026-12-01"
    },
    "status": "open",
    "completed_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "verification_notes": "",
    "root_cause_category": "0ü root_cause_category foreign",
    "five_whys": "{}",
    "effectiveness_verified_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "effectiveness_verified_by": "9ab5b125-9e55-5ac5-84a4-12254591cb4d",
    "created_by": "0ü created_by foreign",
    "id": "b52d528d-1dfe-5d2e-b3de-02024fa568f7",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "source_type": "1ü source_type foreign",
    "source_ref": null,
    "title": "1ü title foreign",
    "description": "",
    "owner_user_id": null,
    "target_date": {
     "day": "2026-12-02"
    },
    "status": "open",
    "completed_at": null,
    "verification_notes": "",
    "root_cause_category": null,
    "five_whys": null,
    "effectiveness_verified_at": null,
    "effectiveness_verified_by": null,
    "created_by": null,
    "id": "2ad2dd1f-638d-5e8e-b375-7b74bc5a4dd3",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "source_type": "2ü source_type foreign",
    "source_ref": "af5deff7-06b0-5e7f-b844-0fae030fe606",
    "title": "2ü title foreign",
    "description": "",
    "owner_user_id": "{ann}",
    "target_date": {
     "day": "2026-12-03"
    },
    "status": "open",
    "completed_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "verification_notes": "",
    "root_cause_category": "",
    "five_whys": "{}",
    "effectiveness_verified_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "effectiveness_verified_by": "7bd100f5-a6af-5d59-ac22-fc0a19c9015c",
    "created_by": "",
    "id": "f8c1b869-aa2a-5931-b123-f54bebd9a57a",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "source_type": "3ü source_type foreign",
    "source_ref": "81d72b6f-f3e2-5aa9-9225-58d5daf102c6",
    "title": "3ü title foreign",
    "description": "3ü description foreign",
    "owner_user_id": "{ben}",
    "target_date": {
     "day": "2026-12-04"
    },
    "status": "3ü status foreign",
    "completed_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "verification_notes": "3ü verification_notes foreign",
    "root_cause_category": "3ü root_cause_category foreign",
    "five_whys": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "effectiveness_verified_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "effectiveness_verified_by": "cd53aa9c-fbc7-5f6c-b6c0-ff5f879b4bbe",
    "created_by": "3ü created_by foreign",
    "id": "0d13f6fb-ece1-5b80-99fc-60afa99a6861",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "source_type": "4ü source_type foreign",
    "source_ref": "30899729-b7a8-542c-988b-206531d61317",
    "title": "4ü title foreign",
    "description": "4ü description foreign",
    "owner_user_id": "{ann}",
    "target_date": {
     "day": "2026-12-05"
    },
    "status": "4ü status foreign",
    "completed_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "verification_notes": "4ü verification_notes foreign",
    "root_cause_category": "4ü root_cause_category foreign",
    "five_whys": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "effectiveness_verified_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "effectiveness_verified_by": "50c38920-136a-5a99-acb9-4f7f7b4fe48a",
    "created_by": "4ü created_by foreign",
    "id": "e0f840e2-38bc-550b-8e62-e4b813220c32",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "source_type": "0ü source_type archived",
    "source_ref": "3cb37cee-4610-5d0b-b589-f5d7aee0b06f",
    "title": "0ü title archived",
    "description": "",
    "owner_user_id": "{ann}",
    "target_date": {
     "day": "2026-12-01"
    },
    "status": "open",
    "completed_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "verification_notes": "",
    "root_cause_category": "0ü root_cause_category archived",
    "five_whys": "{}",
    "effectiveness_verified_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "effectiveness_verified_by": "afeeece1-9957-5301-8f1d-3a30cacc6ac8",
    "created_by": "0ü created_by archived",
    "id": "11e29935-2df4-5c4f-a30e-828c3aae7e3d",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "source_type": "1ü source_type archived",
    "source_ref": null,
    "title": "1ü title archived",
    "description": "",
    "owner_user_id": null,
    "target_date": {
     "day": "2026-12-02"
    },
    "status": "open",
    "completed_at": null,
    "verification_notes": "",
    "root_cause_category": null,
    "five_whys": null,
    "effectiveness_verified_at": null,
    "effectiveness_verified_by": null,
    "created_by": null,
    "id": "29e2994e-f6f1-51c8-a408-53b5d3e2cf3c",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "source_type": "2ü source_type archived",
    "source_ref": "a0b2b374-c53b-5669-bb62-8f681d3143ea",
    "title": "2ü title archived",
    "description": "",
    "owner_user_id": "{ann}",
    "target_date": {
     "day": "2026-12-03"
    },
    "status": "open",
    "completed_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "verification_notes": "",
    "root_cause_category": "",
    "five_whys": "{}",
    "effectiveness_verified_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "effectiveness_verified_by": "d0a50cda-a5c6-534d-bf3e-ef0953243e3c",
    "created_by": "",
    "id": "d88c2f53-3ab9-5f64-a342-01bd8764d89b",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "source_type": "3ü source_type archived",
    "source_ref": "0838a430-76cb-5ebe-8ebc-a0ff300cbb26",
    "title": "3ü title archived",
    "description": "3ü description archived",
    "owner_user_id": "{ben}",
    "target_date": {
     "day": "2026-12-04"
    },
    "status": "3ü status archived",
    "completed_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "verification_notes": "3ü verification_notes archived",
    "root_cause_category": "3ü root_cause_category archived",
    "five_whys": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "effectiveness_verified_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "effectiveness_verified_by": "2af1d367-c5a4-5ef4-81ac-bda9099864a4",
    "created_by": "3ü created_by archived",
    "id": "c23531cc-9590-52cf-b9f2-70e7dbd76af6",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "source_type": "4ü source_type archived",
    "source_ref": "7e103dd3-aff3-5e64-894e-d82d183a5516",
    "title": "4ü title archived",
    "description": "4ü description archived",
    "owner_user_id": "{ann}",
    "target_date": {
     "day": "2026-12-05"
    },
    "status": "4ü status archived",
    "completed_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "verification_notes": "4ü verification_notes archived",
    "root_cause_category": "4ü root_cause_category archived",
    "five_whys": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "effectiveness_verified_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "effectiveness_verified_by": "6ea8eabf-3090-5b10-824c-3a560586ea26",
    "created_by": "4ü created_by archived",
    "id": "1fcf57bf-e726-51d2-8441-98b2b4aeb533",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_hse_advanced_certification": [
   {
    "owner_user_id": "{ann}",
    "owner_name": "0ü owner_name shared",
    "owner_company": "0ü owner_company shared",
    "cert_type": "0ü cert_type shared",
    "issued_by": "0ü issued_by shared",
    "issue_date": {
     "day": "2026-12-01"
    },
    "valid_until": {
     "day": "2026-12-01"
    },
    "document_url": "0ü document_url shared",
    "status": "valid",
    "id": "fe7c699e-66e4-5e45-8d45-f28a86b76ee4",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "owner_user_id": null,
    "owner_name": null,
    "owner_company": null,
    "cert_type": "1ü cert_type shared",
    "issued_by": null,
    "issue_date": {
     "day": "2026-12-02"
    },
    "valid_until": {
     "day": "2026-12-02"
    },
    "document_url": null,
    "status": "valid",
    "id": "bf94b1d4-b3b0-519b-a001-4f48a73f8446",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "owner_user_id": "{ann}",
    "owner_name": "",
    "owner_company": "",
    "cert_type": "2ü cert_type shared",
    "issued_by": "",
    "issue_date": {
     "day": "2026-12-03"
    },
    "valid_until": {
     "day": "2026-12-03"
    },
    "document_url": "",
    "status": "valid",
    "id": "e0c6acef-561a-5e6a-bc67-1de3164436f8",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "owner_user_id": "{ben}",
    "owner_name": "3ü owner_name shared",
    "owner_company": "3ü owner_company shared",
    "cert_type": "3ü cert_type shared",
    "issued_by": "3ü issued_by shared",
    "issue_date": {
     "day": "2026-12-04"
    },
    "valid_until": {
     "day": "2026-12-04"
    },
    "document_url": "3ü document_url shared",
    "status": "3ü status shared",
    "id": "b49d1ae6-8e44-5e08-bbd6-74f5a0d74be1",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "owner_user_id": "{ann}",
    "owner_name": "4ü owner_name shared",
    "owner_company": "4ü owner_company shared",
    "cert_type": "4ü cert_type shared",
    "issued_by": "4ü issued_by shared",
    "issue_date": {
     "day": "2026-12-05"
    },
    "valid_until": {
     "day": "2026-12-05"
    },
    "document_url": "4ü document_url shared",
    "status": "4ü status shared",
    "id": "d3327679-4fd1-5169-a404-82ddba318205",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_hse_advanced_jsa_template": [
   {
    "trade": "0ü trade shared",
    "name": "0ü name shared",
    "task_description": "0ü task_description shared",
    "hazards_json": "[]",
    "required_ppe_json": "[]",
    "region": "0ü region shared",
    "is_active": true,
    "version": 7,
    "created_by": "0ü created_by shared",
    "id": "06f59c2d-d4b9-5f19-baa5-aff38dfd8972",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "trade": "1ü trade shared",
    "name": "1ü name shared",
    "task_description": "1ü task_description shared",
    "hazards_json": "[]",
    "required_ppe_json": "[]",
    "region": null,
    "is_active": false,
    "version": 0,
    "created_by": null,
    "id": "72051a1f-6ec7-54d4-860b-e751f88259dc",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "trade": "2ü trade shared",
    "name": "2ü name shared",
    "task_description": "2ü task_description shared",
    "hazards_json": "[]",
    "required_ppe_json": "[]",
    "region": "",
    "is_active": true,
    "version": 0,
    "created_by": "",
    "id": "20e3fc31-3a65-510c-8d94-0847200ba719",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "trade": "3ü trade shared",
    "name": "3ü name shared",
    "task_description": "3ü task_description shared",
    "hazards_json": "[]",
    "required_ppe_json": "[\"b\", \"ä\", \"\"]",
    "region": "3ü region shared",
    "is_active": false,
    "version": 2147483647,
    "created_by": "3ü created_by shared",
    "id": "f0dc0321-ce26-59b9-908f-60358896468e",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "trade": "4ü trade shared",
    "name": "4ü name shared",
    "task_description": "4ü task_description shared",
    "hazards_json": "[]",
    "required_ppe_json": "[]",
    "region": "4ü region shared",
    "is_active": true,
    "version": -3,
    "created_by": "4ü created_by shared",
    "id": "b71683b7-8567-52ba-a3ac-41bbab880486",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_hse_advanced_jsa": [
   {
    "project_id": "{shared}",
    "task_description": "0ü task_description shared",
    "location": "0ü location shared",
    "work_date": "2026-12-01",
    "prepared_by": "{ann}",
    "approved_by": "{ann}",
    "approved_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "status": "draft",
    "hazards": "[]",
    "required_ppe": "[]",
    "risk_score": 7,
    "created_by": "0ü created_by shared",
    "id": "51e01ce7-825a-5c08-b52f-fef5c3a5a58f",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "task_description": "1ü task_description shared",
    "location": null,
    "work_date": "2026-12-02",
    "prepared_by": null,
    "approved_by": null,
    "approved_at": null,
    "status": "draft",
    "hazards": "[]",
    "required_ppe": "[]",
    "risk_score": 0,
    "created_by": null,
    "id": "c31ab850-dd8a-554b-bb36-7ae2deb9e1d3",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "task_description": "2ü task_description shared",
    "location": "",
    "work_date": "2026-12-03",
    "prepared_by": "{ann}",
    "approved_by": "{ann}",
    "approved_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "status": "draft",
    "hazards": "[]",
    "required_ppe": "[]",
    "risk_score": 0,
    "created_by": "",
    "id": "f8a2092a-fc79-5767-bb5e-ca640471cd2c",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "task_description": "3ü task_description shared",
    "location": "3ü location shared",
    "work_date": "2026-12-04",
    "prepared_by": "{ben}",
    "approved_by": "{ben}",
    "approved_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "status": "3ü status shared",
    "hazards": "[]",
    "required_ppe": "[\"b\", \"ä\", \"\"]",
    "risk_score": 2147483647,
    "created_by": "3ü created_by shared",
    "id": "00d3b1ea-0c1e-53ea-bd03-3583269bedb2",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "task_description": "4ü task_description shared",
    "location": "4ü location shared",
    "work_date": "2026-12-05",
    "prepared_by": "{ann}",
    "approved_by": "{ann}",
    "approved_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "status": "4ü status shared",
    "hazards": "[]",
    "required_ppe": "[]",
    "risk_score": -3,
    "created_by": "4ü created_by shared",
    "id": "fbace2a6-874f-5e43-b492-89d923e8a07f",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "task_description": "0ü task_description own",
    "location": "0ü location own",
    "work_date": "2026-12-01",
    "prepared_by": "{ann}",
    "approved_by": "{ann}",
    "approved_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "status": "draft",
    "hazards": "[]",
    "required_ppe": "[]",
    "risk_score": 7,
    "created_by": "0ü created_by own",
    "id": "546af11d-9aa3-5054-8d53-bf7c7c3078d9",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "task_description": "1ü task_description own",
    "location": null,
    "work_date": "2026-12-02",
    "prepared_by": null,
    "approved_by": null,
    "approved_at": null,
    "status": "draft",
    "hazards": "[]",
    "required_ppe": "[]",
    "risk_score": 0,
    "created_by": null,
    "id": "2bf347ba-3935-598d-aab0-ecadb77b33d4",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "task_description": "2ü task_description own",
    "location": "",
    "work_date": "2026-12-03",
    "prepared_by": "{ann}",
    "approved_by": "{ann}",
    "approved_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "status": "draft",
    "hazards": "[]",
    "required_ppe": "[]",
    "risk_score": 0,
    "created_by": "",
    "id": "158f5460-883b-5dc8-8a8b-c7949cd8a529",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "task_description": "3ü task_description own",
    "location": "3ü location own",
    "work_date": "2026-12-04",
    "prepared_by": "{ben}",
    "approved_by": "{ben}",
    "approved_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "status": "3ü status own",
    "hazards": "[]",
    "required_ppe": "[\"b\", \"ä\", \"\"]",
    "risk_score": 2147483647,
    "created_by": "3ü created_by own",
    "id": "28262203-f330-5ffa-9a42-df75cf8ad1a5",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{own}",
    "task_description": "4ü task_description own",
    "location": "4ü location own",
    "work_date": "2026-12-05",
    "prepared_by": "{ann}",
    "approved_by": "{ann}",
    "approved_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "status": "4ü status own",
    "hazards": "[]",
    "required_ppe": "[]",
    "risk_score": -3,
    "created_by": "4ü created_by own",
    "id": "a906401f-1efc-5069-a086-1ad606625028",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "task_description": "0ü task_description foreign",
    "location": "0ü location foreign",
    "work_date": "2026-12-01",
    "prepared_by": "{ann}",
    "approved_by": "{ann}",
    "approved_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "status": "draft",
    "hazards": "[]",
    "required_ppe": "[]",
    "risk_score": 7,
    "created_by": "0ü created_by foreign",
    "id": "9dc6cba9-fa1f-5081-bd3f-3d9529740454",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "task_description": "1ü task_description foreign",
    "location": null,
    "work_date": "2026-12-02",
    "prepared_by": null,
    "approved_by": null,
    "approved_at": null,
    "status": "draft",
    "hazards": "[]",
    "required_ppe": "[]",
    "risk_score": 0,
    "created_by": null,
    "id": "163991b2-bd13-593d-b81b-5f94d23134e1",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "task_description": "2ü task_description foreign",
    "location": "",
    "work_date": "2026-12-03",
    "prepared_by": "{ann}",
    "approved_by": "{ann}",
    "approved_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "status": "draft",
    "hazards": "[]",
    "required_ppe": "[]",
    "risk_score": 0,
    "created_by": "",
    "id": "a44bf091-1b8d-5a6d-aa47-9760a673de8f",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "task_description": "3ü task_description foreign",
    "location": "3ü location foreign",
    "work_date": "2026-12-04",
    "prepared_by": "{ben}",
    "approved_by": "{ben}",
    "approved_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "status": "3ü status foreign",
    "hazards": "[]",
    "required_ppe": "[\"b\", \"ä\", \"\"]",
    "risk_score": 2147483647,
    "created_by": "3ü created_by foreign",
    "id": "5e22037d-f235-5ca1-9253-5629e4ac3c43",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "task_description": "4ü task_description foreign",
    "location": "4ü location foreign",
    "work_date": "2026-12-05",
    "prepared_by": "{ann}",
    "approved_by": "{ann}",
    "approved_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "status": "4ü status foreign",
    "hazards": "[]",
    "required_ppe": "[]",
    "risk_score": -3,
    "created_by": "4ü created_by foreign",
    "id": "e5542214-a273-5b51-8ee6-8011563cebe1",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "task_description": "0ü task_description archived",
    "location": "0ü location archived",
    "work_date": "2026-12-01",
    "prepared_by": "{ann}",
    "approved_by": "{ann}",
    "approved_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "status": "draft",
    "hazards": "[]",
    "required_ppe": "[]",
    "risk_score": 7,
    "created_by": "0ü created_by archived",
    "id": "363bdb99-d22e-51ef-8ab5-843a137a8479",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "task_description": "1ü task_description archived",
    "location": null,
    "work_date": "2026-12-02",
    "prepared_by": null,
    "approved_by": null,
    "approved_at": null,
    "status": "draft",
    "hazards": "[]",
    "required_ppe": "[]",
    "risk_score": 0,
    "created_by": null,
    "id": "c3ea12c2-355f-598e-bbc7-dfc4bfcf02f4",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "task_description": "2ü task_description archived",
    "location": "",
    "work_date": "2026-12-03",
    "prepared_by": "{ann}",
    "approved_by": "{ann}",
    "approved_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "status": "draft",
    "hazards": "[]",
    "required_ppe": "[]",
    "risk_score": 0,
    "created_by": "",
    "id": "e04e7875-7633-5e59-9157-27f8a80e211b",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "task_description": "3ü task_description archived",
    "location": "3ü location archived",
    "work_date": "2026-12-04",
    "prepared_by": "{ben}",
    "approved_by": "{ben}",
    "approved_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "status": "3ü status archived",
    "hazards": "[]",
    "required_ppe": "[\"b\", \"ä\", \"\"]",
    "risk_score": 2147483647,
    "created_by": "3ü created_by archived",
    "id": "bcc0ae56-06e4-53c4-9dc2-f8de50626816",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "task_description": "4ü task_description archived",
    "location": "4ü location archived",
    "work_date": "2026-12-05",
    "prepared_by": "{ann}",
    "approved_by": "{ann}",
    "approved_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "status": "4ü status archived",
    "hazards": "[]",
    "required_ppe": "[]",
    "risk_score": -3,
    "created_by": "4ü created_by archived",
    "id": "10f13713-2745-56af-8581-fcdac38d39dd",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_hse_advanced_ptw": [
   {
    "project_id": "{shared}",
    "permit_number": "0ü permit_number shared",
    "permit_type": "0ü permit_type shared",
    "description": "",
    "location": "0ü location shared",
    "work_start": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "work_end": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "applicant_id": "{ann}",
    "supervisor_id": "{ann}",
    "jsa_id": "51e01ce7-825a-5c08-b52f-fef5c3a5a58f",
    "status": "requested",
    "approved_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "approved_by": "{ann}",
    "conditions": "",
    "closure_checklist_passed": true,
    "closure_notes": "",
    "prereq_jsa_approved": true,
    "prereq_supervisor_present": true,
    "prereq_fire_watch_assigned": true,
    "prereq_extinguisher_present": true,
    "prereq_atmospheric_test_passed": true,
    "created_by": "0ü created_by shared",
    "id": "06cf5987-6f99-50f7-a384-01cb840e8c4e",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "permit_number": "1ü permit_number shared",
    "permit_type": "1ü permit_type shared",
    "description": "",
    "location": null,
    "work_start": {
     "moment": "2026-12-02T23:00:00+00:00"
    },
    "work_end": {
     "moment": "2026-12-02T23:00:00+00:00"
    },
    "applicant_id": null,
    "supervisor_id": null,
    "jsa_id": null,
    "status": "requested",
    "approved_at": null,
    "approved_by": null,
    "conditions": "",
    "closure_checklist_passed": false,
    "closure_notes": "",
    "prereq_jsa_approved": false,
    "prereq_supervisor_present": false,
    "prereq_fire_watch_assigned": false,
    "prereq_extinguisher_present": false,
    "prereq_atmospheric_test_passed": false,
    "created_by": null,
    "id": "d523e03a-8586-506f-a2a5-836785bc2af9",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "permit_number": "2ü permit_number shared",
    "permit_type": "2ü permit_type shared",
    "description": "",
    "location": "",
    "work_start": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "work_end": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "applicant_id": "{ann}",
    "supervisor_id": "{ann}",
    "jsa_id": "f8a2092a-fc79-5767-bb5e-ca640471cd2c",
    "status": "requested",
    "approved_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "approved_by": "{ann}",
    "conditions": "",
    "closure_checklist_passed": true,
    "closure_notes": "",
    "prereq_jsa_approved": true,
    "prereq_supervisor_present": true,
    "prereq_fire_watch_assigned": true,
    "prereq_extinguisher_present": true,
    "prereq_atmospheric_test_passed": true,
    "created_by": "",
    "id": "0cad04ad-ee66-5682-8d59-e21dfd440fa2",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "permit_number": "3ü permit_number shared",
    "permit_type": "3ü permit_type shared",
    "description": "3ü description shared",
    "location": "3ü location shared",
    "work_start": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "work_end": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "applicant_id": "{ben}",
    "supervisor_id": "{ben}",
    "jsa_id": "00d3b1ea-0c1e-53ea-bd03-3583269bedb2",
    "status": "3ü status shared",
    "approved_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "approved_by": "{ben}",
    "conditions": "3ü conditions shared",
    "closure_checklist_passed": false,
    "closure_notes": "3ü closure_notes shared",
    "prereq_jsa_approved": false,
    "prereq_supervisor_present": false,
    "prereq_fire_watch_assigned": false,
    "prereq_extinguisher_present": false,
    "prereq_atmospheric_test_passed": false,
    "created_by": "3ü created_by shared",
    "id": "658db6b1-976f-56ae-a715-c8243470f930",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "permit_number": "4ü permit_number shared",
    "permit_type": "4ü permit_type shared",
    "description": "4ü description shared",
    "location": "4ü location shared",
    "work_start": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "work_end": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "applicant_id": "{ann}",
    "supervisor_id": "{ann}",
    "jsa_id": "fbace2a6-874f-5e43-b492-89d923e8a07f",
    "status": "4ü status shared",
    "approved_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "approved_by": "{ann}",
    "conditions": "4ü conditions shared",
    "closure_checklist_passed": true,
    "closure_notes": "4ü closure_notes shared",
    "prereq_jsa_approved": true,
    "prereq_supervisor_present": true,
    "prereq_fire_watch_assigned": true,
    "prereq_extinguisher_present": true,
    "prereq_atmospheric_test_passed": true,
    "created_by": "4ü created_by shared",
    "id": "d8d448b1-d612-5f98-94e9-4febae393728",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "permit_number": "0ü permit_number own",
    "permit_type": "0ü permit_type own",
    "description": "",
    "location": "0ü location own",
    "work_start": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "work_end": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "applicant_id": "{ann}",
    "supervisor_id": "{ann}",
    "jsa_id": "546af11d-9aa3-5054-8d53-bf7c7c3078d9",
    "status": "requested",
    "approved_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "approved_by": "{ann}",
    "conditions": "",
    "closure_checklist_passed": true,
    "closure_notes": "",
    "prereq_jsa_approved": true,
    "prereq_supervisor_present": true,
    "prereq_fire_watch_assigned": true,
    "prereq_extinguisher_present": true,
    "prereq_atmospheric_test_passed": true,
    "created_by": "0ü created_by own",
    "id": "89d93f25-2cc7-5345-b876-8545bc2b339a",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "permit_number": "1ü permit_number own",
    "permit_type": "1ü permit_type own",
    "description": "",
    "location": null,
    "work_start": {
     "moment": "2026-12-02T23:00:00+00:00"
    },
    "work_end": {
     "moment": "2026-12-02T23:00:00+00:00"
    },
    "applicant_id": null,
    "supervisor_id": null,
    "jsa_id": null,
    "status": "requested",
    "approved_at": null,
    "approved_by": null,
    "conditions": "",
    "closure_checklist_passed": false,
    "closure_notes": "",
    "prereq_jsa_approved": false,
    "prereq_supervisor_present": false,
    "prereq_fire_watch_assigned": false,
    "prereq_extinguisher_present": false,
    "prereq_atmospheric_test_passed": false,
    "created_by": null,
    "id": "2c053e52-8fd4-5c14-accd-c7ac13d98644",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "permit_number": "2ü permit_number own",
    "permit_type": "2ü permit_type own",
    "description": "",
    "location": "",
    "work_start": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "work_end": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "applicant_id": "{ann}",
    "supervisor_id": "{ann}",
    "jsa_id": "158f5460-883b-5dc8-8a8b-c7949cd8a529",
    "status": "requested",
    "approved_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "approved_by": "{ann}",
    "conditions": "",
    "closure_checklist_passed": true,
    "closure_notes": "",
    "prereq_jsa_approved": true,
    "prereq_supervisor_present": true,
    "prereq_fire_watch_assigned": true,
    "prereq_extinguisher_present": true,
    "prereq_atmospheric_test_passed": true,
    "created_by": "",
    "id": "4fa69f7d-a7de-5a4f-8f84-090b8dec2040",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "permit_number": "3ü permit_number own",
    "permit_type": "3ü permit_type own",
    "description": "3ü description own",
    "location": "3ü location own",
    "work_start": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "work_end": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "applicant_id": "{ben}",
    "supervisor_id": "{ben}",
    "jsa_id": "28262203-f330-5ffa-9a42-df75cf8ad1a5",
    "status": "3ü status own",
    "approved_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "approved_by": "{ben}",
    "conditions": "3ü conditions own",
    "closure_checklist_passed": false,
    "closure_notes": "3ü closure_notes own",
    "prereq_jsa_approved": false,
    "prereq_supervisor_present": false,
    "prereq_fire_watch_assigned": false,
    "prereq_extinguisher_present": false,
    "prereq_atmospheric_test_passed": false,
    "created_by": "3ü created_by own",
    "id": "f1630058-f4cd-5186-88f5-b2e467b95ed0",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{own}",
    "permit_number": "4ü permit_number own",
    "permit_type": "4ü permit_type own",
    "description": "4ü description own",
    "location": "4ü location own",
    "work_start": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "work_end": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "applicant_id": "{ann}",
    "supervisor_id": "{ann}",
    "jsa_id": "a906401f-1efc-5069-a086-1ad606625028",
    "status": "4ü status own",
    "approved_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "approved_by": "{ann}",
    "conditions": "4ü conditions own",
    "closure_checklist_passed": true,
    "closure_notes": "4ü closure_notes own",
    "prereq_jsa_approved": true,
    "prereq_supervisor_present": true,
    "prereq_fire_watch_assigned": true,
    "prereq_extinguisher_present": true,
    "prereq_atmospheric_test_passed": true,
    "created_by": "4ü created_by own",
    "id": "fc9e42b6-5bfb-5dfb-a036-2e213d1434dc",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "permit_number": "0ü permit_number foreign",
    "permit_type": "0ü permit_type foreign",
    "description": "",
    "location": "0ü location foreign",
    "work_start": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "work_end": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "applicant_id": "{ann}",
    "supervisor_id": "{ann}",
    "jsa_id": "9dc6cba9-fa1f-5081-bd3f-3d9529740454",
    "status": "requested",
    "approved_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "approved_by": "{ann}",
    "conditions": "",
    "closure_checklist_passed": true,
    "closure_notes": "",
    "prereq_jsa_approved": true,
    "prereq_supervisor_present": true,
    "prereq_fire_watch_assigned": true,
    "prereq_extinguisher_present": true,
    "prereq_atmospheric_test_passed": true,
    "created_by": "0ü created_by foreign",
    "id": "64f8fa59-5413-530f-ab34-9022af7fabe9",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "permit_number": "1ü permit_number foreign",
    "permit_type": "1ü permit_type foreign",
    "description": "",
    "location": null,
    "work_start": {
     "moment": "2026-12-02T23:00:00+00:00"
    },
    "work_end": {
     "moment": "2026-12-02T23:00:00+00:00"
    },
    "applicant_id": null,
    "supervisor_id": null,
    "jsa_id": null,
    "status": "requested",
    "approved_at": null,
    "approved_by": null,
    "conditions": "",
    "closure_checklist_passed": false,
    "closure_notes": "",
    "prereq_jsa_approved": false,
    "prereq_supervisor_present": false,
    "prereq_fire_watch_assigned": false,
    "prereq_extinguisher_present": false,
    "prereq_atmospheric_test_passed": false,
    "created_by": null,
    "id": "4a5fa452-75b8-5d0d-86af-09b5419fbe4d",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "permit_number": "2ü permit_number foreign",
    "permit_type": "2ü permit_type foreign",
    "description": "",
    "location": "",
    "work_start": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "work_end": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "applicant_id": "{ann}",
    "supervisor_id": "{ann}",
    "jsa_id": "a44bf091-1b8d-5a6d-aa47-9760a673de8f",
    "status": "requested",
    "approved_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "approved_by": "{ann}",
    "conditions": "",
    "closure_checklist_passed": true,
    "closure_notes": "",
    "prereq_jsa_approved": true,
    "prereq_supervisor_present": true,
    "prereq_fire_watch_assigned": true,
    "prereq_extinguisher_present": true,
    "prereq_atmospheric_test_passed": true,
    "created_by": "",
    "id": "088489db-260a-5937-9515-1b753c2c80de",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "permit_number": "3ü permit_number foreign",
    "permit_type": "3ü permit_type foreign",
    "description": "3ü description foreign",
    "location": "3ü location foreign",
    "work_start": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "work_end": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "applicant_id": "{ben}",
    "supervisor_id": "{ben}",
    "jsa_id": "5e22037d-f235-5ca1-9253-5629e4ac3c43",
    "status": "3ü status foreign",
    "approved_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "approved_by": "{ben}",
    "conditions": "3ü conditions foreign",
    "closure_checklist_passed": false,
    "closure_notes": "3ü closure_notes foreign",
    "prereq_jsa_approved": false,
    "prereq_supervisor_present": false,
    "prereq_fire_watch_assigned": false,
    "prereq_extinguisher_present": false,
    "prereq_atmospheric_test_passed": false,
    "created_by": "3ü created_by foreign",
    "id": "de8b3cdd-2677-5433-8e69-6f0b7cea9778",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "permit_number": "4ü permit_number foreign",
    "permit_type": "4ü permit_type foreign",
    "description": "4ü description foreign",
    "location": "4ü location foreign",
    "work_start": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "work_end": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "applicant_id": "{ann}",
    "supervisor_id": "{ann}",
    "jsa_id": "e5542214-a273-5b51-8ee6-8011563cebe1",
    "status": "4ü status foreign",
    "approved_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "approved_by": "{ann}",
    "conditions": "4ü conditions foreign",
    "closure_checklist_passed": true,
    "closure_notes": "4ü closure_notes foreign",
    "prereq_jsa_approved": true,
    "prereq_supervisor_present": true,
    "prereq_fire_watch_assigned": true,
    "prereq_extinguisher_present": true,
    "prereq_atmospheric_test_passed": true,
    "created_by": "4ü created_by foreign",
    "id": "4b700032-d596-5e18-b0d6-216cebbcb9ea",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "permit_number": "0ü permit_number archived",
    "permit_type": "0ü permit_type archived",
    "description": "",
    "location": "0ü location archived",
    "work_start": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "work_end": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "applicant_id": "{ann}",
    "supervisor_id": "{ann}",
    "jsa_id": "363bdb99-d22e-51ef-8ab5-843a137a8479",
    "status": "requested",
    "approved_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "approved_by": "{ann}",
    "conditions": "",
    "closure_checklist_passed": true,
    "closure_notes": "",
    "prereq_jsa_approved": true,
    "prereq_supervisor_present": true,
    "prereq_fire_watch_assigned": true,
    "prereq_extinguisher_present": true,
    "prereq_atmospheric_test_passed": true,
    "created_by": "0ü created_by archived",
    "id": "6a2f0e71-76ab-5879-9c75-a96cbfd9afa6",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "permit_number": "1ü permit_number archived",
    "permit_type": "1ü permit_type archived",
    "description": "",
    "location": null,
    "work_start": {
     "moment": "2026-12-02T23:00:00+00:00"
    },
    "work_end": {
     "moment": "2026-12-02T23:00:00+00:00"
    },
    "applicant_id": null,
    "supervisor_id": null,
    "jsa_id": null,
    "status": "requested",
    "approved_at": null,
    "approved_by": null,
    "conditions": "",
    "closure_checklist_passed": false,
    "closure_notes": "",
    "prereq_jsa_approved": false,
    "prereq_supervisor_present": false,
    "prereq_fire_watch_assigned": false,
    "prereq_extinguisher_present": false,
    "prereq_atmospheric_test_passed": false,
    "created_by": null,
    "id": "1b59a0d4-4759-51c0-bb51-7139cad5a793",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "permit_number": "2ü permit_number archived",
    "permit_type": "2ü permit_type archived",
    "description": "",
    "location": "",
    "work_start": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "work_end": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "applicant_id": "{ann}",
    "supervisor_id": "{ann}",
    "jsa_id": "e04e7875-7633-5e59-9157-27f8a80e211b",
    "status": "requested",
    "approved_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "approved_by": "{ann}",
    "conditions": "",
    "closure_checklist_passed": true,
    "closure_notes": "",
    "prereq_jsa_approved": true,
    "prereq_supervisor_present": true,
    "prereq_fire_watch_assigned": true,
    "prereq_extinguisher_present": true,
    "prereq_atmospheric_test_passed": true,
    "created_by": "",
    "id": "553b4ff3-38d6-5409-8173-ede1131f6670",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "permit_number": "3ü permit_number archived",
    "permit_type": "3ü permit_type archived",
    "description": "3ü description archived",
    "location": "3ü location archived",
    "work_start": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "work_end": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "applicant_id": "{ben}",
    "supervisor_id": "{ben}",
    "jsa_id": "bcc0ae56-06e4-53c4-9dc2-f8de50626816",
    "status": "3ü status archived",
    "approved_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "approved_by": "{ben}",
    "conditions": "3ü conditions archived",
    "closure_checklist_passed": false,
    "closure_notes": "3ü closure_notes archived",
    "prereq_jsa_approved": false,
    "prereq_supervisor_present": false,
    "prereq_fire_watch_assigned": false,
    "prereq_extinguisher_present": false,
    "prereq_atmospheric_test_passed": false,
    "created_by": "3ü created_by archived",
    "id": "94b194bb-6e1c-5a30-b1a0-66532121fec4",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "permit_number": "4ü permit_number archived",
    "permit_type": "4ü permit_type archived",
    "description": "4ü description archived",
    "location": "4ü location archived",
    "work_start": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "work_end": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "applicant_id": "{ann}",
    "supervisor_id": "{ann}",
    "jsa_id": "10f13713-2745-56af-8581-fcdac38d39dd",
    "status": "4ü status archived",
    "approved_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "approved_by": "{ann}",
    "conditions": "4ü conditions archived",
    "closure_checklist_passed": true,
    "closure_notes": "4ü closure_notes archived",
    "prereq_jsa_approved": true,
    "prereq_supervisor_present": true,
    "prereq_fire_watch_assigned": true,
    "prereq_extinguisher_present": true,
    "prereq_atmospheric_test_passed": true,
    "created_by": "4ü created_by archived",
    "id": "1e01ee2c-eed8-5032-888a-aad065c39fb5",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_hse_advanced_ppe_issue": [
   {
    "recipient_user_id": "{ann}",
    "recipient_name": "0ü recipient_name shared",
    "recipient_company": "0ü recipient_company shared",
    "issued_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "issued_by": "{ann}",
    "ppe_type": "0ü ppe_type shared",
    "size": "0ü size shared",
    "brand": "0ü brand shared",
    "serial": "0ü serial shared",
    "valid_until": {
     "day": "2026-12-01"
    },
    "returned_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "status": "issued",
    "id": "45eabb99-a4cc-5d85-b138-1ce0ecbb24bb",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "recipient_user_id": null,
    "recipient_name": null,
    "recipient_company": null,
    "issued_at": {
     "moment": "2026-12-02T23:00:00+00:00"
    },
    "issued_by": null,
    "ppe_type": "1ü ppe_type shared",
    "size": null,
    "brand": null,
    "serial": null,
    "valid_until": null,
    "returned_at": null,
    "status": "issued",
    "id": "24be085f-08bf-5fbb-87cc-41fa15eb734f",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "recipient_user_id": "{ann}",
    "recipient_name": "",
    "recipient_company": "",
    "issued_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "issued_by": "{ann}",
    "ppe_type": "2ü ppe_type shared",
    "size": "",
    "brand": "",
    "serial": "",
    "valid_until": {
     "day": "2026-12-03"
    },
    "returned_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "status": "issued",
    "id": "7f817e1b-a193-5e3e-9f31-806924803734",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "recipient_user_id": "{ben}",
    "recipient_name": "3ü recipient_name shared",
    "recipient_company": "3ü recipient_company shared",
    "issued_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "issued_by": "{ben}",
    "ppe_type": "3ü ppe_type shared",
    "size": "3ü size shared",
    "brand": "3ü brand shared",
    "serial": "3ü serial shared",
    "valid_until": {
     "day": "2026-12-04"
    },
    "returned_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "status": "3ü status shared",
    "id": "d9398041-bb2d-57f0-a216-e88bd8c002d1",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "recipient_user_id": "{ann}",
    "recipient_name": "4ü recipient_name shared",
    "recipient_company": "4ü recipient_company shared",
    "issued_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "issued_by": "{ann}",
    "ppe_type": "4ü ppe_type shared",
    "size": "4ü size shared",
    "brand": "4ü brand shared",
    "serial": "4ü serial shared",
    "valid_until": {
     "day": "2026-12-05"
    },
    "returned_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "status": "4ü status shared",
    "id": "6f0bf6f1-b131-58e1-aa9f-cc4c5267d3ea",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_hse_advanced_toolbox_talk": [
   {
    "project_id": "{shared}",
    "topic_code": "0ü topic_code shared",
    "topic_title": "0ü topic_title shared",
    "conducted_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "conducted_by": "{ann}",
    "language": "en",
    "attendance_count": 7,
    "notes": "",
    "library_topic_ref": "e76f4c4c-11d8-5672-bb1b-29332f4081b5",
    "created_by": "0ü created_by shared",
    "id": "07447ca9-d99c-5a4b-a1a5-97d6e6e516e0",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "topic_code": "1ü topic_code shared",
    "topic_title": "1ü topic_title shared",
    "conducted_at": {
     "moment": "2026-12-02T23:00:00+00:00"
    },
    "conducted_by": null,
    "language": "en",
    "attendance_count": 0,
    "notes": "",
    "library_topic_ref": null,
    "created_by": null,
    "id": "9ef1d36e-69ca-547a-919c-9b073f7fb736",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "topic_code": "2ü topic_code shared",
    "topic_title": "2ü topic_title shared",
    "conducted_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "conducted_by": "{ann}",
    "language": "en",
    "attendance_count": 0,
    "notes": "",
    "library_topic_ref": "e2aa1cdc-c00c-52e7-ac7b-72bc2a50d822",
    "created_by": "",
    "id": "7eddc326-3403-5e1b-b03d-3fbd3fcc19e1",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "topic_code": "3ü topic_code shared",
    "topic_title": "3ü topic_title shared",
    "conducted_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "conducted_by": "{ben}",
    "language": "3ü languag",
    "attendance_count": 2147483647,
    "notes": "3ü notes shared",
    "library_topic_ref": "d55ed7a8-1699-5e0a-88dd-6f49ad42e05b",
    "created_by": "3ü created_by shared",
    "id": "0645d2f0-b7c7-5f4d-b24b-1cb6d6345db1",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "topic_code": "4ü topic_code shared",
    "topic_title": "4ü topic_title shared",
    "conducted_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "conducted_by": "{ann}",
    "language": "4ü languag",
    "attendance_count": -3,
    "notes": "4ü notes shared",
    "library_topic_ref": "85009192-49a5-58ac-a54f-a349d207a80f",
    "created_by": "4ü created_by shared",
    "id": "30c10bd1-cff8-5017-9cd8-6e1ed995cf74",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "topic_code": "0ü topic_code own",
    "topic_title": "0ü topic_title own",
    "conducted_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "conducted_by": "{ann}",
    "language": "en",
    "attendance_count": 7,
    "notes": "",
    "library_topic_ref": "fc2d0c0d-aed3-5169-8cc1-afe0b9085a4f",
    "created_by": "0ü created_by own",
    "id": "8d239ed2-2892-57f9-887e-94f6fa6100bd",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "topic_code": "1ü topic_code own",
    "topic_title": "1ü topic_title own",
    "conducted_at": {
     "moment": "2026-12-02T23:00:00+00:00"
    },
    "conducted_by": null,
    "language": "en",
    "attendance_count": 0,
    "notes": "",
    "library_topic_ref": null,
    "created_by": null,
    "id": "bb2613b4-46dc-5c42-844b-6d341a71f5b2",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "topic_code": "2ü topic_code own",
    "topic_title": "2ü topic_title own",
    "conducted_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "conducted_by": "{ann}",
    "language": "en",
    "attendance_count": 0,
    "notes": "",
    "library_topic_ref": "69a2d3c8-a0d6-53fc-8686-67edbd7ae3d6",
    "created_by": "",
    "id": "d2aec9c9-2509-536f-a97c-28cf74094b93",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "topic_code": "3ü topic_code own",
    "topic_title": "3ü topic_title own",
    "conducted_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "conducted_by": "{ben}",
    "language": "3ü languag",
    "attendance_count": 2147483647,
    "notes": "3ü notes own",
    "library_topic_ref": "0ef91edc-e455-5309-b5e4-eb1e04c22b4c",
    "created_by": "3ü created_by own",
    "id": "92459bac-e4f1-5f50-a2e4-5650fadff1a9",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{own}",
    "topic_code": "4ü topic_code own",
    "topic_title": "4ü topic_title own",
    "conducted_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "conducted_by": "{ann}",
    "language": "4ü languag",
    "attendance_count": -3,
    "notes": "4ü notes own",
    "library_topic_ref": "90ee5e09-2f0d-53b0-96ca-f25c9f4af84c",
    "created_by": "4ü created_by own",
    "id": "0cba0a77-4f2d-553f-8902-94812d5c0853",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "topic_code": "0ü topic_code foreign",
    "topic_title": "0ü topic_title foreign",
    "conducted_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "conducted_by": "{ann}",
    "language": "en",
    "attendance_count": 7,
    "notes": "",
    "library_topic_ref": "3f1bfd8a-c249-5637-a44a-bf7b42f789e2",
    "created_by": "0ü created_by foreign",
    "id": "e184f25f-638a-5d5e-84c3-d8c921522741",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "topic_code": "1ü topic_code foreign",
    "topic_title": "1ü topic_title foreign",
    "conducted_at": {
     "moment": "2026-12-02T23:00:00+00:00"
    },
    "conducted_by": null,
    "language": "en",
    "attendance_count": 0,
    "notes": "",
    "library_topic_ref": null,
    "created_by": null,
    "id": "4feaaecb-7657-55d8-b85e-fb8fcd57c0f4",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "topic_code": "2ü topic_code foreign",
    "topic_title": "2ü topic_title foreign",
    "conducted_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "conducted_by": "{ann}",
    "language": "en",
    "attendance_count": 0,
    "notes": "",
    "library_topic_ref": "2bc30045-5357-5a79-8e5b-0d44f7737b72",
    "created_by": "",
    "id": "d518f74e-9b05-5b87-9c6a-358aa51e4261",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "topic_code": "3ü topic_code foreign",
    "topic_title": "3ü topic_title foreign",
    "conducted_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "conducted_by": "{ben}",
    "language": "3ü languag",
    "attendance_count": 2147483647,
    "notes": "3ü notes foreign",
    "library_topic_ref": "532f9d0c-de7c-5f37-a69f-616ce16ecfde",
    "created_by": "3ü created_by foreign",
    "id": "d60a0877-0d78-55ea-8ed2-4232ac91b5c3",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "topic_code": "4ü topic_code foreign",
    "topic_title": "4ü topic_title foreign",
    "conducted_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "conducted_by": "{ann}",
    "language": "4ü languag",
    "attendance_count": -3,
    "notes": "4ü notes foreign",
    "library_topic_ref": "e5c1dd74-8bdf-511e-a28a-ae563be20eee",
    "created_by": "4ü created_by foreign",
    "id": "ce773b97-9b9d-551c-8086-33f94fda9164",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "topic_code": "0ü topic_code archived",
    "topic_title": "0ü topic_title archived",
    "conducted_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "conducted_by": "{ann}",
    "language": "en",
    "attendance_count": 7,
    "notes": "",
    "library_topic_ref": "400ed297-501b-50a8-a18b-b4b31b4c04fc",
    "created_by": "0ü created_by archived",
    "id": "e88a10c3-3ea5-5c13-9577-d69ad05a1b82",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "topic_code": "1ü topic_code archived",
    "topic_title": "1ü topic_title archived",
    "conducted_at": {
     "moment": "2026-12-02T23:00:00+00:00"
    },
    "conducted_by": null,
    "language": "en",
    "attendance_count": 0,
    "notes": "",
    "library_topic_ref": null,
    "created_by": null,
    "id": "fc52d0a1-c7de-569d-9e3b-524767835aac",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "topic_code": "2ü topic_code archived",
    "topic_title": "2ü topic_title archived",
    "conducted_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "conducted_by": "{ann}",
    "language": "en",
    "attendance_count": 0,
    "notes": "",
    "library_topic_ref": "c6660814-a812-5f56-b49a-0ac6f46239c2",
    "created_by": "",
    "id": "7359040a-1493-5e1c-9c0f-fe433ccfa9a7",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "topic_code": "3ü topic_code archived",
    "topic_title": "3ü topic_title archived",
    "conducted_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "conducted_by": "{ben}",
    "language": "3ü languag",
    "attendance_count": 2147483647,
    "notes": "3ü notes archived",
    "library_topic_ref": "7bd1ce1b-d8a0-5a0f-996e-140bd6546173",
    "created_by": "3ü created_by archived",
    "id": "439bcaa4-f3d9-5c5d-9db7-4f25e5502762",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "topic_code": "4ü topic_code archived",
    "topic_title": "4ü topic_title archived",
    "conducted_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "conducted_by": "{ann}",
    "language": "4ü languag",
    "attendance_count": -3,
    "notes": "4ü notes archived",
    "library_topic_ref": "497658ff-ca07-5749-a361-a9fad319e864",
    "created_by": "4ü created_by archived",
    "id": "bdf87e37-4f20-5caa-806a-207503a6e832",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_hse_advanced_toolbox_topic": [
   {
    "code": "0ü code shared",
    "title": "0ü title shared",
    "content": "",
    "category": "general",
    "language": "en",
    "duration_minutes": 7,
    "version": "1.0",
    "is_active": true,
    "id": "20e67fb2-1f81-55f0-b89e-c97630eb0617",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "code": "1ü code shared",
    "title": "1ü title shared",
    "content": "",
    "category": "general",
    "language": "en",
    "duration_minutes": 0,
    "version": "1.0",
    "is_active": false,
    "id": "dc42e3f0-fb55-5b6c-be4d-6b4b552cc023",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "code": "2ü code shared",
    "title": "2ü title shared",
    "content": "",
    "category": "general",
    "language": "en",
    "duration_minutes": 0,
    "version": "1.0",
    "is_active": true,
    "id": "d5495baa-f40d-579e-8ae4-7c1785673751",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "code": "3ü code shared",
    "title": "3ü title shared",
    "content": "3ü content shared",
    "category": "3ü category shared",
    "language": "3ü languag",
    "duration_minutes": 2147483647,
    "version": "3ü version shared",
    "is_active": false,
    "id": "6e2fcaef-86d8-5745-9bd4-a6eb208d48b0",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "code": "4ü code shared",
    "title": "4ü title shared",
    "content": "4ü content shared",
    "category": "4ü category shared",
    "language": "4ü languag",
    "duration_minutes": -3,
    "version": "4ü version shared",
    "is_active": true,
    "id": "25e98ef2-b826-5432-a8f0-314c5b1e14c1",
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
   "name": "list_audits: all rows",
   "path": "/api/v1/hse-advanced/audits/?project_id={shared}",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_audits: offset = 0",
   "path": "/api/v1/hse-advanced/audits/?project_id={shared}&offset=0",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_audits: offset = 2",
   "path": "/api/v1/hse-advanced/audits/?project_id={shared}&offset=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_audits: offset = 1000",
   "path": "/api/v1/hse-advanced/audits/?project_id={shared}&offset=1000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_audits: bad offset='-1'",
   "path": "/api/v1/hse-advanced/audits/?project_id={shared}&offset=-1",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_audits: bad offset='x'",
   "path": "/api/v1/hse-advanced/audits/?project_id={shared}&offset=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_audits: bad offset='1.5'",
   "path": "/api/v1/hse-advanced/audits/?project_id={shared}&offset=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_audits: bad offset=''",
   "path": "/api/v1/hse-advanced/audits/?project_id={shared}&offset=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_audits: limit = 1",
   "path": "/api/v1/hse-advanced/audits/?project_id={shared}&limit=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_audits: limit = 2",
   "path": "/api/v1/hse-advanced/audits/?project_id={shared}&limit=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_audits: limit = 100",
   "path": "/api/v1/hse-advanced/audits/?project_id={shared}&limit=100",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_audits: bad limit='0'",
   "path": "/api/v1/hse-advanced/audits/?project_id={shared}&limit=0",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_audits: bad limit='101'",
   "path": "/api/v1/hse-advanced/audits/?project_id={shared}&limit=101",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_audits: bad limit='x'",
   "path": "/api/v1/hse-advanced/audits/?project_id={shared}&limit=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_audits: bad limit='1.5'",
   "path": "/api/v1/hse-advanced/audits/?project_id={shared}&limit=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_audits: bad limit=''",
   "path": "/api/v1/hse-advanced/audits/?project_id={shared}&limit=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_audits: status = 'scheduled'",
   "path": "/api/v1/hse-advanced/audits/?project_id={shared}&status=scheduled",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_audits: status = 'ü'",
   "path": "/api/v1/hse-advanced/audits/?project_id={shared}&status=%C3%BC",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_audits: status = 'no such text'",
   "path": "/api/v1/hse-advanced/audits/?project_id={shared}&status=no%20such%20text",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_audits: status = '%'",
   "path": "/api/v1/hse-advanced/audits/?project_id={shared}&status=%25",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_audits: status = ''",
   "path": "/api/v1/hse-advanced/audits/?project_id={shared}&status=",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_audits: second page of one",
   "path": "/api/v1/hse-advanced/audits/?project_id={shared}&limit=1&offset=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_audits: behind the last page",
   "path": "/api/v1/hse-advanced/audits/?project_id={shared}&offset=100000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_audits: an unknown parameter",
   "path": "/api/v1/hse-advanced/audits/?project_id={shared}&no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_capas: all rows",
   "path": "/api/v1/hse-advanced/capas/?project_id={shared}",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_capas: offset = 0",
   "path": "/api/v1/hse-advanced/capas/?project_id={shared}&offset=0",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_capas: offset = 2",
   "path": "/api/v1/hse-advanced/capas/?project_id={shared}&offset=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_capas: offset = 1000",
   "path": "/api/v1/hse-advanced/capas/?project_id={shared}&offset=1000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_capas: bad offset='-1'",
   "path": "/api/v1/hse-advanced/capas/?project_id={shared}&offset=-1",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_capas: bad offset='x'",
   "path": "/api/v1/hse-advanced/capas/?project_id={shared}&offset=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_capas: bad offset='1.5'",
   "path": "/api/v1/hse-advanced/capas/?project_id={shared}&offset=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_capas: bad offset=''",
   "path": "/api/v1/hse-advanced/capas/?project_id={shared}&offset=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_capas: limit = 1",
   "path": "/api/v1/hse-advanced/capas/?project_id={shared}&limit=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_capas: limit = 2",
   "path": "/api/v1/hse-advanced/capas/?project_id={shared}&limit=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_capas: limit = 100",
   "path": "/api/v1/hse-advanced/capas/?project_id={shared}&limit=100",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_capas: bad limit='0'",
   "path": "/api/v1/hse-advanced/capas/?project_id={shared}&limit=0",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_capas: bad limit='101'",
   "path": "/api/v1/hse-advanced/capas/?project_id={shared}&limit=101",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_capas: bad limit='x'",
   "path": "/api/v1/hse-advanced/capas/?project_id={shared}&limit=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_capas: bad limit='1.5'",
   "path": "/api/v1/hse-advanced/capas/?project_id={shared}&limit=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_capas: bad limit=''",
   "path": "/api/v1/hse-advanced/capas/?project_id={shared}&limit=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_capas: status = 'open'",
   "path": "/api/v1/hse-advanced/capas/?project_id={shared}&status=open",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_capas: status = 'ü'",
   "path": "/api/v1/hse-advanced/capas/?project_id={shared}&status=%C3%BC",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_capas: status = 'no such text'",
   "path": "/api/v1/hse-advanced/capas/?project_id={shared}&status=no%20such%20text",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_capas: status = '%'",
   "path": "/api/v1/hse-advanced/capas/?project_id={shared}&status=%25",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_capas: status = ''",
   "path": "/api/v1/hse-advanced/capas/?project_id={shared}&status=",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_capas: second page of one",
   "path": "/api/v1/hse-advanced/capas/?project_id={shared}&limit=1&offset=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_capas: behind the last page",
   "path": "/api/v1/hse-advanced/capas/?project_id={shared}&offset=100000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_capas: an unknown parameter",
   "path": "/api/v1/hse-advanced/capas/?project_id={shared}&no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_certifications: all rows",
   "path": "/api/v1/hse-advanced/certifications/",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_certifications: offset = 0",
   "path": "/api/v1/hse-advanced/certifications/?offset=0",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_certifications: offset = 2",
   "path": "/api/v1/hse-advanced/certifications/?offset=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_certifications: offset = 1000",
   "path": "/api/v1/hse-advanced/certifications/?offset=1000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_certifications: bad offset='-1'",
   "path": "/api/v1/hse-advanced/certifications/?offset=-1",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_certifications: bad offset='x'",
   "path": "/api/v1/hse-advanced/certifications/?offset=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_certifications: bad offset='1.5'",
   "path": "/api/v1/hse-advanced/certifications/?offset=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_certifications: bad offset=''",
   "path": "/api/v1/hse-advanced/certifications/?offset=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_certifications: limit = 1",
   "path": "/api/v1/hse-advanced/certifications/?limit=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_certifications: limit = 2",
   "path": "/api/v1/hse-advanced/certifications/?limit=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_certifications: limit = 100",
   "path": "/api/v1/hse-advanced/certifications/?limit=100",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_certifications: bad limit='0'",
   "path": "/api/v1/hse-advanced/certifications/?limit=0",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_certifications: bad limit='101'",
   "path": "/api/v1/hse-advanced/certifications/?limit=101",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_certifications: bad limit='x'",
   "path": "/api/v1/hse-advanced/certifications/?limit=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_certifications: bad limit='1.5'",
   "path": "/api/v1/hse-advanced/certifications/?limit=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_certifications: bad limit=''",
   "path": "/api/v1/hse-advanced/certifications/?limit=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_certifications: owner_user_id of a row",
   "path": "/api/v1/hse-advanced/certifications/?owner_user_id={ann}",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_certifications: owner_user_id of nothing",
   "path": "/api/v1/hse-advanced/certifications/?owner_user_id=63ab4b91-1ad7-52ba-9404-6f813f1d9941",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_certifications: bad owner_user_id='nothing'",
   "path": "/api/v1/hse-advanced/certifications/?owner_user_id=nothing",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_certifications: bad owner_user_id=''",
   "path": "/api/v1/hse-advanced/certifications/?owner_user_id=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_certifications: status = 'valid'",
   "path": "/api/v1/hse-advanced/certifications/?status=valid",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_certifications: status = 'ü'",
   "path": "/api/v1/hse-advanced/certifications/?status=%C3%BC",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_certifications: status = 'no such text'",
   "path": "/api/v1/hse-advanced/certifications/?status=no%20such%20text",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_certifications: status = '%'",
   "path": "/api/v1/hse-advanced/certifications/?status=%25",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_certifications: status = ''",
   "path": "/api/v1/hse-advanced/certifications/?status=",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_certifications: second page of one",
   "path": "/api/v1/hse-advanced/certifications/?limit=1&offset=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_certifications: behind the last page",
   "path": "/api/v1/hse-advanced/certifications/?offset=100000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_certifications: an unknown parameter",
   "path": "/api/v1/hse-advanced/certifications/?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_certification: row 0",
   "path": "/api/v1/hse-advanced/certifications/fe7c699e-66e4-5e45-8d45-f28a86b76ee4",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_certification: row 1",
   "path": "/api/v1/hse-advanced/certifications/bf94b1d4-b3b0-519b-a001-4f48a73f8446",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_certification: row 2",
   "path": "/api/v1/hse-advanced/certifications/e0c6acef-561a-5e6a-bc67-1de3164436f8",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_certification: row 3",
   "path": "/api/v1/hse-advanced/certifications/b49d1ae6-8e44-5e08-bbd6-74f5a0d74be1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_certification: row 4",
   "path": "/api/v1/hse-advanced/certifications/d3327679-4fd1-5169-a404-82ddba318205",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_certification: an unknown id",
   "path": "/api/v1/hse-advanced/certifications/e2ac4b89-6099-55b1-988f-f502609c5bb4",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_certification: no id",
   "path": "/api/v1/hse-advanced/certifications/nothing",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "get_certification: an unknown parameter",
   "path": "/api/v1/hse-advanced/certifications/fe7c699e-66e4-5e45-8d45-f28a86b76ee4?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_jsa_templates: all rows",
   "path": "/api/v1/hse-advanced/jsa-templates/",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_jsa_templates: trade = '0ü trade shared'",
   "path": "/api/v1/hse-advanced/jsa-templates/?trade=0%C3%BC%20trade%20shared",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_jsa_templates: trade = 'ü'",
   "path": "/api/v1/hse-advanced/jsa-templates/?trade=%C3%BC",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_jsa_templates: trade = 'no such text'",
   "path": "/api/v1/hse-advanced/jsa-templates/?trade=no%20such%20text",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_jsa_templates: trade = '%'",
   "path": "/api/v1/hse-advanced/jsa-templates/?trade=%25",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_jsa_templates: trade = ''",
   "path": "/api/v1/hse-advanced/jsa-templates/?trade=",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_jsa_templates: bad trade='xxxxxxxxxxxxxxxxxxxx'",
   "path": "/api/v1/hse-advanced/jsa-templates/?trade=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_jsa_templates: region = '0ü region shared'",
   "path": "/api/v1/hse-advanced/jsa-templates/?region=0%C3%BC%20region%20shared",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_jsa_templates: region = 'ü'",
   "path": "/api/v1/hse-advanced/jsa-templates/?region=%C3%BC",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_jsa_templates: region = 'no such text'",
   "path": "/api/v1/hse-advanced/jsa-templates/?region=no%20such%20text",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_jsa_templates: region = '%'",
   "path": "/api/v1/hse-advanced/jsa-templates/?region=%25",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_jsa_templates: region = ''",
   "path": "/api/v1/hse-advanced/jsa-templates/?region=",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_jsa_templates: bad region='xxxxxxxxxxxxxxxxxxxx'",
   "path": "/api/v1/hse-advanced/jsa-templates/?region=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_jsa_templates: is_active on",
   "path": "/api/v1/hse-advanced/jsa-templates/?is_active=true",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_jsa_templates: is_active off",
   "path": "/api/v1/hse-advanced/jsa-templates/?is_active=false",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_jsa_templates: bad is_active='nothing'",
   "path": "/api/v1/hse-advanced/jsa-templates/?is_active=nothing",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_jsa_templates: bad is_active=''",
   "path": "/api/v1/hse-advanced/jsa-templates/?is_active=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_jsa_templates: offset = 0",
   "path": "/api/v1/hse-advanced/jsa-templates/?offset=0",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_jsa_templates: offset = 2",
   "path": "/api/v1/hse-advanced/jsa-templates/?offset=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_jsa_templates: offset = 1000",
   "path": "/api/v1/hse-advanced/jsa-templates/?offset=1000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_jsa_templates: bad offset='-1'",
   "path": "/api/v1/hse-advanced/jsa-templates/?offset=-1",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_jsa_templates: bad offset='x'",
   "path": "/api/v1/hse-advanced/jsa-templates/?offset=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_jsa_templates: bad offset='1.5'",
   "path": "/api/v1/hse-advanced/jsa-templates/?offset=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_jsa_templates: bad offset=''",
   "path": "/api/v1/hse-advanced/jsa-templates/?offset=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_jsa_templates: limit = 1",
   "path": "/api/v1/hse-advanced/jsa-templates/?limit=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_jsa_templates: limit = 2",
   "path": "/api/v1/hse-advanced/jsa-templates/?limit=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_jsa_templates: limit = 500",
   "path": "/api/v1/hse-advanced/jsa-templates/?limit=500",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_jsa_templates: bad limit='0'",
   "path": "/api/v1/hse-advanced/jsa-templates/?limit=0",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_jsa_templates: bad limit='501'",
   "path": "/api/v1/hse-advanced/jsa-templates/?limit=501",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_jsa_templates: bad limit='x'",
   "path": "/api/v1/hse-advanced/jsa-templates/?limit=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_jsa_templates: bad limit='1.5'",
   "path": "/api/v1/hse-advanced/jsa-templates/?limit=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_jsa_templates: bad limit=''",
   "path": "/api/v1/hse-advanced/jsa-templates/?limit=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_jsa_templates: second page of one",
   "path": "/api/v1/hse-advanced/jsa-templates/?limit=1&offset=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_jsa_templates: behind the last page",
   "path": "/api/v1/hse-advanced/jsa-templates/?offset=100000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_jsa_templates: an unknown parameter",
   "path": "/api/v1/hse-advanced/jsa-templates/?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_jsa: all rows",
   "path": "/api/v1/hse-advanced/jsa/?project_id={shared}",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_jsa: offset = 0",
   "path": "/api/v1/hse-advanced/jsa/?project_id={shared}&offset=0",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_jsa: offset = 2",
   "path": "/api/v1/hse-advanced/jsa/?project_id={shared}&offset=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_jsa: offset = 1000",
   "path": "/api/v1/hse-advanced/jsa/?project_id={shared}&offset=1000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_jsa: bad offset='-1'",
   "path": "/api/v1/hse-advanced/jsa/?project_id={shared}&offset=-1",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_jsa: bad offset='x'",
   "path": "/api/v1/hse-advanced/jsa/?project_id={shared}&offset=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_jsa: bad offset='1.5'",
   "path": "/api/v1/hse-advanced/jsa/?project_id={shared}&offset=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_jsa: bad offset=''",
   "path": "/api/v1/hse-advanced/jsa/?project_id={shared}&offset=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_jsa: limit = 1",
   "path": "/api/v1/hse-advanced/jsa/?project_id={shared}&limit=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_jsa: limit = 2",
   "path": "/api/v1/hse-advanced/jsa/?project_id={shared}&limit=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_jsa: limit = 100",
   "path": "/api/v1/hse-advanced/jsa/?project_id={shared}&limit=100",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_jsa: bad limit='0'",
   "path": "/api/v1/hse-advanced/jsa/?project_id={shared}&limit=0",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_jsa: bad limit='101'",
   "path": "/api/v1/hse-advanced/jsa/?project_id={shared}&limit=101",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_jsa: bad limit='x'",
   "path": "/api/v1/hse-advanced/jsa/?project_id={shared}&limit=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_jsa: bad limit='1.5'",
   "path": "/api/v1/hse-advanced/jsa/?project_id={shared}&limit=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_jsa: bad limit=''",
   "path": "/api/v1/hse-advanced/jsa/?project_id={shared}&limit=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_jsa: status = 'draft'",
   "path": "/api/v1/hse-advanced/jsa/?project_id={shared}&status=draft",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_jsa: status = 'ü'",
   "path": "/api/v1/hse-advanced/jsa/?project_id={shared}&status=%C3%BC",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_jsa: status = 'no such text'",
   "path": "/api/v1/hse-advanced/jsa/?project_id={shared}&status=no%20such%20text",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_jsa: status = '%'",
   "path": "/api/v1/hse-advanced/jsa/?project_id={shared}&status=%25",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_jsa: status = ''",
   "path": "/api/v1/hse-advanced/jsa/?project_id={shared}&status=",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_jsa: second page of one",
   "path": "/api/v1/hse-advanced/jsa/?project_id={shared}&limit=1&offset=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_jsa: behind the last page",
   "path": "/api/v1/hse-advanced/jsa/?project_id={shared}&offset=100000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_jsa: an unknown parameter",
   "path": "/api/v1/hse-advanced/jsa/?project_id={shared}&no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_permits: all rows",
   "path": "/api/v1/hse-advanced/permits/?project_id={shared}",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_permits: offset = 0",
   "path": "/api/v1/hse-advanced/permits/?project_id={shared}&offset=0",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_permits: offset = 2",
   "path": "/api/v1/hse-advanced/permits/?project_id={shared}&offset=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_permits: offset = 1000",
   "path": "/api/v1/hse-advanced/permits/?project_id={shared}&offset=1000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_permits: bad offset='-1'",
   "path": "/api/v1/hse-advanced/permits/?project_id={shared}&offset=-1",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_permits: bad offset='x'",
   "path": "/api/v1/hse-advanced/permits/?project_id={shared}&offset=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_permits: bad offset='1.5'",
   "path": "/api/v1/hse-advanced/permits/?project_id={shared}&offset=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_permits: bad offset=''",
   "path": "/api/v1/hse-advanced/permits/?project_id={shared}&offset=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_permits: limit = 1",
   "path": "/api/v1/hse-advanced/permits/?project_id={shared}&limit=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_permits: limit = 2",
   "path": "/api/v1/hse-advanced/permits/?project_id={shared}&limit=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_permits: limit = 100",
   "path": "/api/v1/hse-advanced/permits/?project_id={shared}&limit=100",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_permits: bad limit='0'",
   "path": "/api/v1/hse-advanced/permits/?project_id={shared}&limit=0",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_permits: bad limit='101'",
   "path": "/api/v1/hse-advanced/permits/?project_id={shared}&limit=101",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_permits: bad limit='x'",
   "path": "/api/v1/hse-advanced/permits/?project_id={shared}&limit=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_permits: bad limit='1.5'",
   "path": "/api/v1/hse-advanced/permits/?project_id={shared}&limit=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_permits: bad limit=''",
   "path": "/api/v1/hse-advanced/permits/?project_id={shared}&limit=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_permits: status = 'requested'",
   "path": "/api/v1/hse-advanced/permits/?project_id={shared}&status=requested",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_permits: status = 'ü'",
   "path": "/api/v1/hse-advanced/permits/?project_id={shared}&status=%C3%BC",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_permits: status = 'no such text'",
   "path": "/api/v1/hse-advanced/permits/?project_id={shared}&status=no%20such%20text",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_permits: status = '%'",
   "path": "/api/v1/hse-advanced/permits/?project_id={shared}&status=%25",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_permits: status = ''",
   "path": "/api/v1/hse-advanced/permits/?project_id={shared}&status=",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_permits: type = 'ü'",
   "path": "/api/v1/hse-advanced/permits/?project_id={shared}&type=%C3%BC",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_permits: type = 'no such text'",
   "path": "/api/v1/hse-advanced/permits/?project_id={shared}&type=no%20such%20text",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_permits: type = '%'",
   "path": "/api/v1/hse-advanced/permits/?project_id={shared}&type=%25",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_permits: type = ''",
   "path": "/api/v1/hse-advanced/permits/?project_id={shared}&type=",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_permits: second page of one",
   "path": "/api/v1/hse-advanced/permits/?project_id={shared}&limit=1&offset=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_permits: behind the last page",
   "path": "/api/v1/hse-advanced/permits/?project_id={shared}&offset=100000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_permits: an unknown parameter",
   "path": "/api/v1/hse-advanced/permits/?project_id={shared}&no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_ppe: all rows",
   "path": "/api/v1/hse-advanced/ppe-issues/",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_ppe: offset = 0",
   "path": "/api/v1/hse-advanced/ppe-issues/?offset=0",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_ppe: offset = 2",
   "path": "/api/v1/hse-advanced/ppe-issues/?offset=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_ppe: offset = 1000",
   "path": "/api/v1/hse-advanced/ppe-issues/?offset=1000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_ppe: bad offset='-1'",
   "path": "/api/v1/hse-advanced/ppe-issues/?offset=-1",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_ppe: bad offset='x'",
   "path": "/api/v1/hse-advanced/ppe-issues/?offset=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_ppe: bad offset='1.5'",
   "path": "/api/v1/hse-advanced/ppe-issues/?offset=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_ppe: bad offset=''",
   "path": "/api/v1/hse-advanced/ppe-issues/?offset=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_ppe: limit = 1",
   "path": "/api/v1/hse-advanced/ppe-issues/?limit=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_ppe: limit = 2",
   "path": "/api/v1/hse-advanced/ppe-issues/?limit=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_ppe: limit = 100",
   "path": "/api/v1/hse-advanced/ppe-issues/?limit=100",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_ppe: bad limit='0'",
   "path": "/api/v1/hse-advanced/ppe-issues/?limit=0",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_ppe: bad limit='101'",
   "path": "/api/v1/hse-advanced/ppe-issues/?limit=101",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_ppe: bad limit='x'",
   "path": "/api/v1/hse-advanced/ppe-issues/?limit=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_ppe: bad limit='1.5'",
   "path": "/api/v1/hse-advanced/ppe-issues/?limit=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_ppe: bad limit=''",
   "path": "/api/v1/hse-advanced/ppe-issues/?limit=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_ppe: recipient_user_id of a row",
   "path": "/api/v1/hse-advanced/ppe-issues/?recipient_user_id={ann}",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_ppe: recipient_user_id of nothing",
   "path": "/api/v1/hse-advanced/ppe-issues/?recipient_user_id=63ab4b91-1ad7-52ba-9404-6f813f1d9941",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_ppe: bad recipient_user_id='nothing'",
   "path": "/api/v1/hse-advanced/ppe-issues/?recipient_user_id=nothing",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_ppe: bad recipient_user_id=''",
   "path": "/api/v1/hse-advanced/ppe-issues/?recipient_user_id=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_ppe: status = 'issued'",
   "path": "/api/v1/hse-advanced/ppe-issues/?status=issued",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_ppe: status = 'ü'",
   "path": "/api/v1/hse-advanced/ppe-issues/?status=%C3%BC",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_ppe: status = 'no such text'",
   "path": "/api/v1/hse-advanced/ppe-issues/?status=no%20such%20text",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_ppe: status = '%'",
   "path": "/api/v1/hse-advanced/ppe-issues/?status=%25",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_ppe: status = ''",
   "path": "/api/v1/hse-advanced/ppe-issues/?status=",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_ppe: second page of one",
   "path": "/api/v1/hse-advanced/ppe-issues/?limit=1&offset=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_ppe: behind the last page",
   "path": "/api/v1/hse-advanced/ppe-issues/?offset=100000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_ppe: an unknown parameter",
   "path": "/api/v1/hse-advanced/ppe-issues/?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_ppe: row 0",
   "path": "/api/v1/hse-advanced/ppe-issues/45eabb99-a4cc-5d85-b138-1ce0ecbb24bb",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_ppe: row 1",
   "path": "/api/v1/hse-advanced/ppe-issues/24be085f-08bf-5fbb-87cc-41fa15eb734f",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_ppe: row 2",
   "path": "/api/v1/hse-advanced/ppe-issues/7f817e1b-a193-5e3e-9f31-806924803734",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_ppe: row 3",
   "path": "/api/v1/hse-advanced/ppe-issues/d9398041-bb2d-57f0-a216-e88bd8c002d1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_ppe: row 4",
   "path": "/api/v1/hse-advanced/ppe-issues/6f0bf6f1-b131-58e1-aa9f-cc4c5267d3ea",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_ppe: an unknown id",
   "path": "/api/v1/hse-advanced/ppe-issues/abb14ee3-4b16-5ffc-9fe6-19ca71b2c34d",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_ppe: no id",
   "path": "/api/v1/hse-advanced/ppe-issues/nothing",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "get_ppe: an unknown parameter",
   "path": "/api/v1/hse-advanced/ppe-issues/45eabb99-a4cc-5d85-b138-1ce0ecbb24bb?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_toolbox_talks: all rows",
   "path": "/api/v1/hse-advanced/toolbox-talks/?project_id={shared}",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_toolbox_talks: offset = 0",
   "path": "/api/v1/hse-advanced/toolbox-talks/?project_id={shared}&offset=0",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_toolbox_talks: offset = 2",
   "path": "/api/v1/hse-advanced/toolbox-talks/?project_id={shared}&offset=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_toolbox_talks: offset = 1000",
   "path": "/api/v1/hse-advanced/toolbox-talks/?project_id={shared}&offset=1000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_toolbox_talks: bad offset='-1'",
   "path": "/api/v1/hse-advanced/toolbox-talks/?project_id={shared}&offset=-1",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_toolbox_talks: bad offset='x'",
   "path": "/api/v1/hse-advanced/toolbox-talks/?project_id={shared}&offset=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_toolbox_talks: bad offset='1.5'",
   "path": "/api/v1/hse-advanced/toolbox-talks/?project_id={shared}&offset=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_toolbox_talks: bad offset=''",
   "path": "/api/v1/hse-advanced/toolbox-talks/?project_id={shared}&offset=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_toolbox_talks: limit = 1",
   "path": "/api/v1/hse-advanced/toolbox-talks/?project_id={shared}&limit=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_toolbox_talks: limit = 2",
   "path": "/api/v1/hse-advanced/toolbox-talks/?project_id={shared}&limit=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_toolbox_talks: limit = 100",
   "path": "/api/v1/hse-advanced/toolbox-talks/?project_id={shared}&limit=100",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_toolbox_talks: bad limit='0'",
   "path": "/api/v1/hse-advanced/toolbox-talks/?project_id={shared}&limit=0",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_toolbox_talks: bad limit='101'",
   "path": "/api/v1/hse-advanced/toolbox-talks/?project_id={shared}&limit=101",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_toolbox_talks: bad limit='x'",
   "path": "/api/v1/hse-advanced/toolbox-talks/?project_id={shared}&limit=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_toolbox_talks: bad limit='1.5'",
   "path": "/api/v1/hse-advanced/toolbox-talks/?project_id={shared}&limit=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_toolbox_talks: bad limit=''",
   "path": "/api/v1/hse-advanced/toolbox-talks/?project_id={shared}&limit=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_toolbox_talks: second page of one",
   "path": "/api/v1/hse-advanced/toolbox-talks/?project_id={shared}&limit=1&offset=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_toolbox_talks: behind the last page",
   "path": "/api/v1/hse-advanced/toolbox-talks/?project_id={shared}&offset=100000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_toolbox_talks: an unknown parameter",
   "path": "/api/v1/hse-advanced/toolbox-talks/?project_id={shared}&no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_topics: all rows",
   "path": "/api/v1/hse-advanced/toolbox-topics/",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_topics: offset = 0",
   "path": "/api/v1/hse-advanced/toolbox-topics/?offset=0",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_topics: offset = 2",
   "path": "/api/v1/hse-advanced/toolbox-topics/?offset=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_topics: offset = 1000",
   "path": "/api/v1/hse-advanced/toolbox-topics/?offset=1000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_topics: bad offset='-1'",
   "path": "/api/v1/hse-advanced/toolbox-topics/?offset=-1",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_topics: bad offset='x'",
   "path": "/api/v1/hse-advanced/toolbox-topics/?offset=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_topics: bad offset='1.5'",
   "path": "/api/v1/hse-advanced/toolbox-topics/?offset=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_topics: bad offset=''",
   "path": "/api/v1/hse-advanced/toolbox-topics/?offset=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_topics: limit = 1",
   "path": "/api/v1/hse-advanced/toolbox-topics/?limit=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_topics: limit = 2",
   "path": "/api/v1/hse-advanced/toolbox-topics/?limit=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_topics: limit = 500",
   "path": "/api/v1/hse-advanced/toolbox-topics/?limit=500",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_topics: bad limit='0'",
   "path": "/api/v1/hse-advanced/toolbox-topics/?limit=0",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_topics: bad limit='501'",
   "path": "/api/v1/hse-advanced/toolbox-topics/?limit=501",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_topics: bad limit='x'",
   "path": "/api/v1/hse-advanced/toolbox-topics/?limit=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_topics: bad limit='1.5'",
   "path": "/api/v1/hse-advanced/toolbox-topics/?limit=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_topics: bad limit=''",
   "path": "/api/v1/hse-advanced/toolbox-topics/?limit=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_topics: is_active on",
   "path": "/api/v1/hse-advanced/toolbox-topics/?is_active=true",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_topics: is_active off",
   "path": "/api/v1/hse-advanced/toolbox-topics/?is_active=false",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_topics: bad is_active='nothing'",
   "path": "/api/v1/hse-advanced/toolbox-topics/?is_active=nothing",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_topics: bad is_active=''",
   "path": "/api/v1/hse-advanced/toolbox-topics/?is_active=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_topics: language = 'en'",
   "path": "/api/v1/hse-advanced/toolbox-topics/?language=en",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_topics: language = 'ü'",
   "path": "/api/v1/hse-advanced/toolbox-topics/?language=%C3%BC",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_topics: language = 'no such text'",
   "path": "/api/v1/hse-advanced/toolbox-topics/?language=no%20such%20text",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_topics: language = '%'",
   "path": "/api/v1/hse-advanced/toolbox-topics/?language=%25",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_topics: language = ''",
   "path": "/api/v1/hse-advanced/toolbox-topics/?language=",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_topics: second page of one",
   "path": "/api/v1/hse-advanced/toolbox-topics/?limit=1&offset=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_topics: behind the last page",
   "path": "/api/v1/hse-advanced/toolbox-topics/?offset=100000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_topics: an unknown parameter",
   "path": "/api/v1/hse-advanced/toolbox-topics/?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  }
 ]
}
""")
