"""Written by rust/port.py."""

from kit import written

ROWS, CASES = written(r"""
{
 "rows": {
  "oe_site_supervision_visit": [
   {
    "project_id": "{shared}",
    "planned_date": {
     "day": "2026-12-01"
    },
    "actual_date": {
     "day": "2026-12-01"
    },
    "visitor": "",
    "discipline": "general",
    "status": "planned",
    "summary": "",
    "photo_refs": "[]",
    "metadata": "{}",
    "created_by": "0ü created_by shared",
    "id": "95595a2b-1045-52b5-926f-cb85097e517f",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "planned_date": null,
    "actual_date": null,
    "visitor": "",
    "discipline": "general",
    "status": "planned",
    "summary": "",
    "photo_refs": "[]",
    "metadata": "{}",
    "created_by": null,
    "id": "e79c6e21-2bfd-5634-8862-590838d46742",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "planned_date": {
     "day": "2026-12-03"
    },
    "actual_date": {
     "day": "2026-12-03"
    },
    "visitor": "",
    "discipline": "general",
    "status": "planned",
    "summary": "",
    "photo_refs": "[]",
    "metadata": "{}",
    "created_by": "",
    "id": "aaa5174c-9133-539d-8f06-0609a32f523b",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "planned_date": {
     "day": "2026-12-04"
    },
    "actual_date": {
     "day": "2026-12-04"
    },
    "visitor": "3ü visitor shared",
    "discipline": "3ü discipline shared",
    "status": "3ü status shared",
    "summary": "3ü summary shared",
    "photo_refs": "[\"b\", \"ä\", \"\"]",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "created_by": "3ü created_by shared",
    "id": "90c65ae6-2835-5a39-9a48-98fca7c9ffdd",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "planned_date": {
     "day": "2026-12-05"
    },
    "actual_date": {
     "day": "2026-12-05"
    },
    "visitor": "4ü visitor shared",
    "discipline": "4ü discipline shared",
    "status": "4ü status shared",
    "summary": "4ü summary shared",
    "photo_refs": "[]",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "created_by": "4ü created_by shared",
    "id": "8f753cd2-9ac7-5c87-9e52-4a478e86b948",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "planned_date": {
     "day": "2026-12-01"
    },
    "actual_date": {
     "day": "2026-12-01"
    },
    "visitor": "",
    "discipline": "general",
    "status": "planned",
    "summary": "",
    "photo_refs": "[]",
    "metadata": "{}",
    "created_by": "0ü created_by own",
    "id": "e5d06a49-e49b-520d-baf8-058fb25dcaf3",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "planned_date": null,
    "actual_date": null,
    "visitor": "",
    "discipline": "general",
    "status": "planned",
    "summary": "",
    "photo_refs": "[]",
    "metadata": "{}",
    "created_by": null,
    "id": "3e59a8a5-67e0-5275-8a9f-22bb22a58675",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "planned_date": {
     "day": "2026-12-03"
    },
    "actual_date": {
     "day": "2026-12-03"
    },
    "visitor": "",
    "discipline": "general",
    "status": "planned",
    "summary": "",
    "photo_refs": "[]",
    "metadata": "{}",
    "created_by": "",
    "id": "0f737056-2ce0-53f0-b9b8-0daeac81e837",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "planned_date": {
     "day": "2026-12-04"
    },
    "actual_date": {
     "day": "2026-12-04"
    },
    "visitor": "3ü visitor own",
    "discipline": "3ü discipline own",
    "status": "3ü status own",
    "summary": "3ü summary own",
    "photo_refs": "[\"b\", \"ä\", \"\"]",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "created_by": "3ü created_by own",
    "id": "ae435a27-53ed-5172-8ae5-2c95186da99b",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{own}",
    "planned_date": {
     "day": "2026-12-05"
    },
    "actual_date": {
     "day": "2026-12-05"
    },
    "visitor": "4ü visitor own",
    "discipline": "4ü discipline own",
    "status": "4ü status own",
    "summary": "4ü summary own",
    "photo_refs": "[]",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "created_by": "4ü created_by own",
    "id": "6b589c65-364b-5f34-84d4-de5148402d46",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "planned_date": {
     "day": "2026-12-01"
    },
    "actual_date": {
     "day": "2026-12-01"
    },
    "visitor": "",
    "discipline": "general",
    "status": "planned",
    "summary": "",
    "photo_refs": "[]",
    "metadata": "{}",
    "created_by": "0ü created_by foreign",
    "id": "e4f84dff-fe66-5854-82d1-94d679ee36b4",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "planned_date": null,
    "actual_date": null,
    "visitor": "",
    "discipline": "general",
    "status": "planned",
    "summary": "",
    "photo_refs": "[]",
    "metadata": "{}",
    "created_by": null,
    "id": "01f454e4-3225-5f55-9138-19fc78dceaa2",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "planned_date": {
     "day": "2026-12-03"
    },
    "actual_date": {
     "day": "2026-12-03"
    },
    "visitor": "",
    "discipline": "general",
    "status": "planned",
    "summary": "",
    "photo_refs": "[]",
    "metadata": "{}",
    "created_by": "",
    "id": "22bb2bd3-68e5-5a9f-9c87-f180dedb1c83",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "planned_date": {
     "day": "2026-12-04"
    },
    "actual_date": {
     "day": "2026-12-04"
    },
    "visitor": "3ü visitor foreign",
    "discipline": "3ü discipline foreign",
    "status": "3ü status foreig",
    "summary": "3ü summary foreign",
    "photo_refs": "[\"b\", \"ä\", \"\"]",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "created_by": "3ü created_by foreign",
    "id": "b0659b04-3e2b-59ed-9e4a-6ebea44429a8",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "planned_date": {
     "day": "2026-12-05"
    },
    "actual_date": {
     "day": "2026-12-05"
    },
    "visitor": "4ü visitor foreign",
    "discipline": "4ü discipline foreign",
    "status": "4ü status foreig",
    "summary": "4ü summary foreign",
    "photo_refs": "[]",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "created_by": "4ü created_by foreign",
    "id": "79412350-ad13-5ec5-a97b-9733b7f1b8c0",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "planned_date": {
     "day": "2026-12-01"
    },
    "actual_date": {
     "day": "2026-12-01"
    },
    "visitor": "",
    "discipline": "general",
    "status": "planned",
    "summary": "",
    "photo_refs": "[]",
    "metadata": "{}",
    "created_by": "0ü created_by archived",
    "id": "730c7ad8-2850-5f0d-ae4b-762e2a6f8c71",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "planned_date": null,
    "actual_date": null,
    "visitor": "",
    "discipline": "general",
    "status": "planned",
    "summary": "",
    "photo_refs": "[]",
    "metadata": "{}",
    "created_by": null,
    "id": "fe9cfa63-f1ee-5c48-ae58-2e2e435e1428",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "planned_date": {
     "day": "2026-12-03"
    },
    "actual_date": {
     "day": "2026-12-03"
    },
    "visitor": "",
    "discipline": "general",
    "status": "planned",
    "summary": "",
    "photo_refs": "[]",
    "metadata": "{}",
    "created_by": "",
    "id": "00c01423-1b27-56c6-996c-dc0e007514af",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "planned_date": {
     "day": "2026-12-04"
    },
    "actual_date": {
     "day": "2026-12-04"
    },
    "visitor": "3ü visitor archived",
    "discipline": "3ü discipline archived",
    "status": "3ü status archiv",
    "summary": "3ü summary archived",
    "photo_refs": "[\"b\", \"ä\", \"\"]",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "created_by": "3ü created_by archived",
    "id": "7c8b8ae8-978e-55de-bf94-5e1b328092aa",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "planned_date": {
     "day": "2026-12-05"
    },
    "actual_date": {
     "day": "2026-12-05"
    },
    "visitor": "4ü visitor archived",
    "discipline": "4ü discipline archived",
    "status": "4ü status archiv",
    "summary": "4ü summary archived",
    "photo_refs": "[]",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "created_by": "4ü created_by archived",
    "id": "39ca1bbe-1d0f-51d5-b6b6-adac8f6cddb4",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_site_supervision_entry": [
   {
    "visit_id": "95595a2b-1045-52b5-926f-cb85097e517f",
    "project_id": "{shared}",
    "ordinal": "",
    "observation": "",
    "category": "conformance",
    "structured_fields": "{}",
    "links_to_change_ref": "0ü links_to_change_ref shared",
    "status": "open",
    "resolved_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "created_by": "0ü created_by shared",
    "id": "ebc20f5b-87f5-51a0-a4ce-b9761e73186b",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "visit_id": "e79c6e21-2bfd-5634-8862-590838d46742",
    "project_id": "{shared}",
    "ordinal": "",
    "observation": "",
    "category": "conformance",
    "structured_fields": "{}",
    "links_to_change_ref": null,
    "status": "open",
    "resolved_at": null,
    "created_by": null,
    "id": "32fa1c8b-38cb-53da-83f0-8a77c01167e3",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "visit_id": "aaa5174c-9133-539d-8f06-0609a32f523b",
    "project_id": "{shared}",
    "ordinal": "",
    "observation": "",
    "category": "conformance",
    "structured_fields": "{}",
    "links_to_change_ref": "",
    "status": "open",
    "resolved_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "created_by": "",
    "id": "75f7a96d-274d-5683-8775-9e53268210d9",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "visit_id": "90c65ae6-2835-5a39-9a48-98fca7c9ffdd",
    "project_id": "{shared}",
    "ordinal": "3ü ordinal shared",
    "observation": "3ü observation shared",
    "category": "3ü category shared",
    "structured_fields": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "links_to_change_ref": "3ü links_to_change_ref shared",
    "status": "3ü status shared",
    "resolved_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "created_by": "3ü created_by shared",
    "id": "24faf221-28e8-5f8f-9d7a-b810826c0231",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "visit_id": "8f753cd2-9ac7-5c87-9e52-4a478e86b948",
    "project_id": "{shared}",
    "ordinal": "4ü ordinal shared",
    "observation": "4ü observation shared",
    "category": "4ü category shared",
    "structured_fields": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "links_to_change_ref": "4ü links_to_change_ref shared",
    "status": "4ü status shared",
    "resolved_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "created_by": "4ü created_by shared",
    "id": "6b1a3e94-264d-5284-a6fb-ada5269b5a82",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "visit_id": "e5d06a49-e49b-520d-baf8-058fb25dcaf3",
    "project_id": "{own}",
    "ordinal": "",
    "observation": "",
    "category": "conformance",
    "structured_fields": "{}",
    "links_to_change_ref": "0ü links_to_change_ref own",
    "status": "open",
    "resolved_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "created_by": "0ü created_by own",
    "id": "57118486-97eb-55ea-8574-1950b2d727a5",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "visit_id": "3e59a8a5-67e0-5275-8a9f-22bb22a58675",
    "project_id": "{own}",
    "ordinal": "",
    "observation": "",
    "category": "conformance",
    "structured_fields": "{}",
    "links_to_change_ref": null,
    "status": "open",
    "resolved_at": null,
    "created_by": null,
    "id": "a31d4c55-7872-5517-a15d-c4698b7348b0",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "visit_id": "0f737056-2ce0-53f0-b9b8-0daeac81e837",
    "project_id": "{own}",
    "ordinal": "",
    "observation": "",
    "category": "conformance",
    "structured_fields": "{}",
    "links_to_change_ref": "",
    "status": "open",
    "resolved_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "created_by": "",
    "id": "ae3a3d6b-205f-5de1-b23c-57d41da7af05",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "visit_id": "ae435a27-53ed-5172-8ae5-2c95186da99b",
    "project_id": "{own}",
    "ordinal": "3ü ordinal own",
    "observation": "3ü observation own",
    "category": "3ü category own",
    "structured_fields": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "links_to_change_ref": "3ü links_to_change_ref own",
    "status": "3ü status own",
    "resolved_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "created_by": "3ü created_by own",
    "id": "c7ee4dc3-ea7f-5495-ab77-2e07cadee2a5",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "visit_id": "6b589c65-364b-5f34-84d4-de5148402d46",
    "project_id": "{own}",
    "ordinal": "4ü ordinal own",
    "observation": "4ü observation own",
    "category": "4ü category own",
    "structured_fields": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "links_to_change_ref": "4ü links_to_change_ref own",
    "status": "4ü status own",
    "resolved_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "created_by": "4ü created_by own",
    "id": "534f4267-ecf5-52d4-874f-fb414733dd8f",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "visit_id": "e4f84dff-fe66-5854-82d1-94d679ee36b4",
    "project_id": "{foreign}",
    "ordinal": "",
    "observation": "",
    "category": "conformance",
    "structured_fields": "{}",
    "links_to_change_ref": "0ü links_to_change_ref foreign",
    "status": "open",
    "resolved_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "created_by": "0ü created_by foreign",
    "id": "02d64c28-f510-5ac9-ab7b-8a62bad38210",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "visit_id": "01f454e4-3225-5f55-9138-19fc78dceaa2",
    "project_id": "{foreign}",
    "ordinal": "",
    "observation": "",
    "category": "conformance",
    "structured_fields": "{}",
    "links_to_change_ref": null,
    "status": "open",
    "resolved_at": null,
    "created_by": null,
    "id": "81aaa590-5eb1-55e2-8a5d-3758165c604e",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "visit_id": "22bb2bd3-68e5-5a9f-9c87-f180dedb1c83",
    "project_id": "{foreign}",
    "ordinal": "",
    "observation": "",
    "category": "conformance",
    "structured_fields": "{}",
    "links_to_change_ref": "",
    "status": "open",
    "resolved_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "created_by": "",
    "id": "23d808a5-6653-511c-addf-b36823ca9565",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "visit_id": "b0659b04-3e2b-59ed-9e4a-6ebea44429a8",
    "project_id": "{foreign}",
    "ordinal": "3ü ordinal foreign",
    "observation": "3ü observation foreign",
    "category": "3ü category foreign",
    "structured_fields": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "links_to_change_ref": "3ü links_to_change_ref foreign",
    "status": "3ü status foreign",
    "resolved_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "created_by": "3ü created_by foreign",
    "id": "7ac3f55b-ab45-55b7-b9c0-d69830b80565",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "visit_id": "79412350-ad13-5ec5-a97b-9733b7f1b8c0",
    "project_id": "{foreign}",
    "ordinal": "4ü ordinal foreign",
    "observation": "4ü observation foreign",
    "category": "4ü category foreign",
    "structured_fields": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "links_to_change_ref": "4ü links_to_change_ref foreign",
    "status": "4ü status foreign",
    "resolved_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "created_by": "4ü created_by foreign",
    "id": "80bc72ae-c7df-5c56-a69d-b0bd4cdfea77",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "visit_id": "730c7ad8-2850-5f0d-ae4b-762e2a6f8c71",
    "project_id": "{archived}",
    "ordinal": "",
    "observation": "",
    "category": "conformance",
    "structured_fields": "{}",
    "links_to_change_ref": "0ü links_to_change_ref archived",
    "status": "open",
    "resolved_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "created_by": "0ü created_by archived",
    "id": "1d288e14-50bd-523e-9f96-ad58d06c8b45",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "visit_id": "fe9cfa63-f1ee-5c48-ae58-2e2e435e1428",
    "project_id": "{archived}",
    "ordinal": "",
    "observation": "",
    "category": "conformance",
    "structured_fields": "{}",
    "links_to_change_ref": null,
    "status": "open",
    "resolved_at": null,
    "created_by": null,
    "id": "50b3c9ef-c67a-5371-90fc-f73aacdbed95",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "visit_id": "00c01423-1b27-56c6-996c-dc0e007514af",
    "project_id": "{archived}",
    "ordinal": "",
    "observation": "",
    "category": "conformance",
    "structured_fields": "{}",
    "links_to_change_ref": "",
    "status": "open",
    "resolved_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "created_by": "",
    "id": "6e97815b-9d53-5a84-a090-a66566fbd58b",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "visit_id": "7c8b8ae8-978e-55de-bf94-5e1b328092aa",
    "project_id": "{archived}",
    "ordinal": "3ü ordinal archived",
    "observation": "3ü observation archived",
    "category": "3ü category archived",
    "structured_fields": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "links_to_change_ref": "3ü links_to_change_ref archived",
    "status": "3ü status archived",
    "resolved_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "created_by": "3ü created_by archived",
    "id": "37a2bc3c-1a87-5099-b770-9e3ef75851dc",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "visit_id": "39ca1bbe-1d0f-51d5-b6b6-adac8f6cddb4",
    "project_id": "{archived}",
    "ordinal": "4ü ordinal archived",
    "observation": "4ü observation archived",
    "category": "4ü category archived",
    "structured_fields": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "links_to_change_ref": "4ü links_to_change_ref archived",
    "status": "4ü status archived",
    "resolved_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "created_by": "4ü created_by archived",
    "id": "00603d2b-4300-57ac-9408-9e751e4310cd",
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
   "name": "get_entry: row 0",
   "path": "/api/v1/site-supervision/entries/ebc20f5b-87f5-51a0-a4ce-b9761e73186b/",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_entry: row 1",
   "path": "/api/v1/site-supervision/entries/32fa1c8b-38cb-53da-83f0-8a77c01167e3/",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_entry: row 2",
   "path": "/api/v1/site-supervision/entries/75f7a96d-274d-5683-8775-9e53268210d9/",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_entry: row 3",
   "path": "/api/v1/site-supervision/entries/24faf221-28e8-5f8f-9d7a-b810826c0231/",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_entry: row 4",
   "path": "/api/v1/site-supervision/entries/6b1a3e94-264d-5284-a6fb-ada5269b5a82/",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_entry: a row of a foreign project",
   "path": "/api/v1/site-supervision/entries/57118486-97eb-55ea-8574-1950b2d727a5/",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_entry: an unknown id",
   "path": "/api/v1/site-supervision/entries/5aede6c9-dbfd-5aab-9e6d-8c165a89eff8/",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_entry: no id",
   "path": "/api/v1/site-supervision/entries/nothing/",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "get_entry: an unknown parameter",
   "path": "/api/v1/site-supervision/entries/ebc20f5b-87f5-51a0-a4ce-b9761e73186b/?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_visit: row 0",
   "path": "/api/v1/site-supervision/visits/95595a2b-1045-52b5-926f-cb85097e517f/",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_visit: row 1",
   "path": "/api/v1/site-supervision/visits/e79c6e21-2bfd-5634-8862-590838d46742/",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_visit: row 2",
   "path": "/api/v1/site-supervision/visits/aaa5174c-9133-539d-8f06-0609a32f523b/",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_visit: row 3",
   "path": "/api/v1/site-supervision/visits/90c65ae6-2835-5a39-9a48-98fca7c9ffdd/",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_visit: row 4",
   "path": "/api/v1/site-supervision/visits/8f753cd2-9ac7-5c87-9e52-4a478e86b948/",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_visit: a row of a foreign project",
   "path": "/api/v1/site-supervision/visits/e5d06a49-e49b-520d-baf8-058fb25dcaf3/",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_visit: an unknown id",
   "path": "/api/v1/site-supervision/visits/5437686a-abf6-5c11-8be8-b1eb1035f45d/",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_visit: no id",
   "path": "/api/v1/site-supervision/visits/nothing/",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "get_visit: an unknown parameter",
   "path": "/api/v1/site-supervision/visits/95595a2b-1045-52b5-926f-cb85097e517f/?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_visits: all rows",
   "path": "/api/v1/site-supervision/visits/?project_id={shared}",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_visits: status = 'planned'",
   "path": "/api/v1/site-supervision/visits/?project_id={shared}&status=planned",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_visits: status = 'ü'",
   "path": "/api/v1/site-supervision/visits/?project_id={shared}&status=%C3%BC",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_visits: status = 'no such text'",
   "path": "/api/v1/site-supervision/visits/?project_id={shared}&status=no%20such%20text",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_visits: status = '%'",
   "path": "/api/v1/site-supervision/visits/?project_id={shared}&status=%25",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_visits: status = ''",
   "path": "/api/v1/site-supervision/visits/?project_id={shared}&status=",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_visits: discipline = 'general'",
   "path": "/api/v1/site-supervision/visits/?project_id={shared}&discipline=general",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_visits: discipline = 'ü'",
   "path": "/api/v1/site-supervision/visits/?project_id={shared}&discipline=%C3%BC",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_visits: discipline = 'no such text'",
   "path": "/api/v1/site-supervision/visits/?project_id={shared}&discipline=no%20such%20text",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_visits: discipline = '%'",
   "path": "/api/v1/site-supervision/visits/?project_id={shared}&discipline=%25",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_visits: discipline = ''",
   "path": "/api/v1/site-supervision/visits/?project_id={shared}&discipline=",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_visits: an unknown parameter",
   "path": "/api/v1/site-supervision/visits/?project_id={shared}&no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_visit_entries: row 0",
   "path": "/api/v1/site-supervision/visits/ebc20f5b-87f5-51a0-a4ce-b9761e73186b/entries/",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_visit_entries: row 1",
   "path": "/api/v1/site-supervision/visits/32fa1c8b-38cb-53da-83f0-8a77c01167e3/entries/",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_visit_entries: row 2",
   "path": "/api/v1/site-supervision/visits/75f7a96d-274d-5683-8775-9e53268210d9/entries/",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_visit_entries: row 3",
   "path": "/api/v1/site-supervision/visits/24faf221-28e8-5f8f-9d7a-b810826c0231/entries/",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_visit_entries: row 4",
   "path": "/api/v1/site-supervision/visits/6b1a3e94-264d-5284-a6fb-ada5269b5a82/entries/",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_visit_entries: a row of a foreign project",
   "path": "/api/v1/site-supervision/visits/57118486-97eb-55ea-8574-1950b2d727a5/entries/",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "list_visit_entries: an unknown id",
   "path": "/api/v1/site-supervision/visits/5aede6c9-dbfd-5aab-9e6d-8c165a89eff8/entries/",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "list_visit_entries: no id",
   "path": "/api/v1/site-supervision/visits/nothing/entries/",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "list_visit_entries: an unknown parameter",
   "path": "/api/v1/site-supervision/visits/ebc20f5b-87f5-51a0-a4ce-b9761e73186b/entries/?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  }
 ]
}
""")
