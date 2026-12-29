"""Written by rust/port.py."""

from kit import written

ROWS, CASES = written(r"""
{
 "rows": {
  "oe_subcontractors_subcontractor": [
   {
    "contact_id": "ce08626f-f5ca-5ebc-8ce8-0f31f34a6839",
    "legal_name": "0ü legal_name shared",
    "trade_name": "0ü trade_name shared",
    "party_kind": "0ü party_kind shared",
    "tax_id": "0ü tax_id shared",
    "trade_categories": "[]",
    "prequalification_status": "pending",
    "rating_score": {
     "decimal": "1.5"
    },
    "country": "0ü",
    "address": "{}",
    "website": "0ü website shared",
    "notes": "0ü notes shared",
    "is_active": true,
    "prequal_score": 7,
    "insurance_expiry_date": {
     "day": "2026-12-01"
    },
    "insurance_doc_id": "fd6bf054-0dfb-5fff-9943-079cef037a6a",
    "prequal_questionnaire": "{}",
    "prequal_completed_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "blocked_reason": "0ü blocked_reason shared",
    "is_blocked": true,
    "created_by": "0ü created_by shared",
    "metadata": "{}",
    "id": "b17983f6-7b7d-5bf3-94b8-3065df2a86c5",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "contact_id": null,
    "legal_name": "1ü legal_name shared",
    "trade_name": null,
    "party_kind": null,
    "tax_id": null,
    "trade_categories": "[]",
    "prequalification_status": "pending",
    "rating_score": {
     "decimal": "0"
    },
    "country": null,
    "address": null,
    "website": null,
    "notes": null,
    "is_active": false,
    "prequal_score": null,
    "insurance_expiry_date": null,
    "insurance_doc_id": null,
    "prequal_questionnaire": null,
    "prequal_completed_at": null,
    "blocked_reason": null,
    "is_blocked": false,
    "created_by": null,
    "metadata": "{}",
    "id": "d0c5f772-fcb8-5a49-b19a-37c83ba56507",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "contact_id": "6d834648-d33b-5420-b8f4-30f7807968ca",
    "legal_name": "2ü legal_name shared",
    "trade_name": "",
    "party_kind": "",
    "tax_id": "",
    "trade_categories": "[]",
    "prequalification_status": "pending",
    "rating_score": {
     "decimal": "0"
    },
    "country": "",
    "address": "{}",
    "website": "",
    "notes": "",
    "is_active": true,
    "prequal_score": 0,
    "insurance_expiry_date": {
     "day": "2026-12-03"
    },
    "insurance_doc_id": "9990b9a8-8240-5119-98c2-e5c4ba8dd0c4",
    "prequal_questionnaire": "{}",
    "prequal_completed_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "blocked_reason": "",
    "is_blocked": true,
    "created_by": "",
    "metadata": "{}",
    "id": "f545e234-902e-5b1a-9740-0bc3ea660bee",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "contact_id": "4d8fef07-c498-58ae-9351-ad707bea271c",
    "legal_name": "3ü legal_name shared",
    "trade_name": "3ü trade_name shared",
    "party_kind": "3ü party_kind shared",
    "tax_id": "3ü tax_id shared",
    "trade_categories": "[\"b\", \"ä\", \"\"]",
    "prequalification_status": "3ü prequalification_status share",
    "rating_score": {
     "decimal": "999"
    },
    "country": "3ü",
    "address": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "website": "3ü website shared",
    "notes": "3ü notes shared",
    "is_active": false,
    "prequal_score": 2147483647,
    "insurance_expiry_date": {
     "day": "2026-12-04"
    },
    "insurance_doc_id": "c690de55-a578-599c-8014-025d251117ef",
    "prequal_questionnaire": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "prequal_completed_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "blocked_reason": "3ü blocked_reason shared",
    "is_blocked": false,
    "created_by": "3ü created_by shared",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "c0597c88-59d0-55b0-b625-5a4fc2f81769",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "contact_id": "65acd39f-8ea4-5294-88d0-8d6553ed1394",
    "legal_name": "4ü legal_name shared",
    "trade_name": "4ü trade_name shared",
    "party_kind": "4ü party_kind shared",
    "tax_id": "4ü tax_id shared",
    "trade_categories": "[]",
    "prequalification_status": "4ü prequalification_status share",
    "rating_score": {
     "decimal": "-0.01"
    },
    "country": "4ü",
    "address": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "website": "4ü website shared",
    "notes": "4ü notes shared",
    "is_active": true,
    "prequal_score": -3,
    "insurance_expiry_date": {
     "day": "2026-12-05"
    },
    "insurance_doc_id": "3cb66609-913b-59f9-adc1-8b50da007575",
    "prequal_questionnaire": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "prequal_completed_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "blocked_reason": "4ü blocked_reason shared",
    "is_blocked": true,
    "created_by": "4ü created_by shared",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "e72db8ad-0bc7-5e10-b179-1873b6239eef",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_subcontractors_prequalification": [
   {
    "subcontractor_id": "b17983f6-7b7d-5bf3-94b8-3065df2a86c5",
    "submitted_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "status": "draft",
    "answers": "{}",
    "reviewer_id": "0ü reviewer_id shared",
    "decision_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "decision_notes": "0ü decision_notes shared",
    "created_by": "0ü created_by shared",
    "id": "9d66a2e8-78fc-5c45-aae6-0fdfed80dc9f",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "subcontractor_id": "d0c5f772-fcb8-5a49-b19a-37c83ba56507",
    "submitted_at": null,
    "status": "draft",
    "answers": "{}",
    "reviewer_id": null,
    "decision_at": null,
    "decision_notes": null,
    "created_by": null,
    "id": "75e2ec85-39d8-50a3-bbac-d3d5b65deadb",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "subcontractor_id": "f545e234-902e-5b1a-9740-0bc3ea660bee",
    "submitted_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "status": "draft",
    "answers": "{}",
    "reviewer_id": "",
    "decision_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "decision_notes": "",
    "created_by": "",
    "id": "2728ef49-3929-5771-8b3d-3750973949e7",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "subcontractor_id": "c0597c88-59d0-55b0-b625-5a4fc2f81769",
    "submitted_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "status": "3ü status shared",
    "answers": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "reviewer_id": "3ü reviewer_id shared",
    "decision_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "decision_notes": "3ü decision_notes shared",
    "created_by": "3ü created_by shared",
    "id": "9de2ac22-80f5-5234-ae53-653c6c75b33b",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "subcontractor_id": "e72db8ad-0bc7-5e10-b179-1873b6239eef",
    "submitted_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "status": "4ü status shared",
    "answers": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "reviewer_id": "4ü reviewer_id shared",
    "decision_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "decision_notes": "4ü decision_notes shared",
    "created_by": "4ü created_by shared",
    "id": "2af69d9c-535e-5472-9f3b-d8673b7fc98a",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_subcontractors_subcontractor_contact": [
   {
    "subcontractor_id": "b17983f6-7b7d-5bf3-94b8-3065df2a86c5",
    "contact_id": "ce08626f-f5ca-5ebc-8ce8-0f31f34a6839",
    "name": "0ü name shared",
    "role": "0ü role shared",
    "email": "0ü email shared",
    "phone": "0ü phone shared",
    "primary": true,
    "id": "d2cefc5a-7b24-5c34-824c-0780fcd69903",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "subcontractor_id": "d0c5f772-fcb8-5a49-b19a-37c83ba56507",
    "contact_id": null,
    "name": "1ü name shared",
    "role": null,
    "email": null,
    "phone": null,
    "primary": false,
    "id": "49663763-f483-51ff-96f6-989b153cd720",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "subcontractor_id": "f545e234-902e-5b1a-9740-0bc3ea660bee",
    "contact_id": "6d834648-d33b-5420-b8f4-30f7807968ca",
    "name": "2ü name shared",
    "role": "",
    "email": "",
    "phone": "",
    "primary": true,
    "id": "aa6a184d-4d9a-5db2-a2cb-22468bd799b9",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "subcontractor_id": "c0597c88-59d0-55b0-b625-5a4fc2f81769",
    "contact_id": "4d8fef07-c498-58ae-9351-ad707bea271c",
    "name": "3ü name shared",
    "role": "3ü role shared",
    "email": "3ü email shared",
    "phone": "3ü phone shared",
    "primary": false,
    "id": "6dcd152c-e922-5942-8c25-66a5fd94dba6",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "subcontractor_id": "e72db8ad-0bc7-5e10-b179-1873b6239eef",
    "contact_id": "65acd39f-8ea4-5294-88d0-8d6553ed1394",
    "name": "4ü name shared",
    "role": "4ü role shared",
    "email": "4ü email shared",
    "phone": "4ü phone shared",
    "primary": true,
    "id": "ea49b15b-84ff-5f3d-a00f-a1230ce58616",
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
   "name": "list_subcontractors: all rows",
   "path": "/api/v1/subcontractors/subcontractors/",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_subcontractors: offset = 0",
   "path": "/api/v1/subcontractors/subcontractors/?offset=0",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_subcontractors: offset = 2",
   "path": "/api/v1/subcontractors/subcontractors/?offset=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_subcontractors: offset = 1000",
   "path": "/api/v1/subcontractors/subcontractors/?offset=1000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_subcontractors: bad offset='-1'",
   "path": "/api/v1/subcontractors/subcontractors/?offset=-1",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_subcontractors: bad offset='x'",
   "path": "/api/v1/subcontractors/subcontractors/?offset=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_subcontractors: bad offset='1.5'",
   "path": "/api/v1/subcontractors/subcontractors/?offset=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_subcontractors: bad offset=''",
   "path": "/api/v1/subcontractors/subcontractors/?offset=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_subcontractors: limit = 1",
   "path": "/api/v1/subcontractors/subcontractors/?limit=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_subcontractors: limit = 2",
   "path": "/api/v1/subcontractors/subcontractors/?limit=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_subcontractors: limit = 200",
   "path": "/api/v1/subcontractors/subcontractors/?limit=200",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_subcontractors: bad limit='0'",
   "path": "/api/v1/subcontractors/subcontractors/?limit=0",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_subcontractors: bad limit='201'",
   "path": "/api/v1/subcontractors/subcontractors/?limit=201",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_subcontractors: bad limit='x'",
   "path": "/api/v1/subcontractors/subcontractors/?limit=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_subcontractors: bad limit='1.5'",
   "path": "/api/v1/subcontractors/subcontractors/?limit=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_subcontractors: bad limit=''",
   "path": "/api/v1/subcontractors/subcontractors/?limit=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_subcontractors: prequalification_status = 'pending'",
   "path": "/api/v1/subcontractors/subcontractors/?prequalification_status=pending",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_subcontractors: prequalification_status = 'ü'",
   "path": "/api/v1/subcontractors/subcontractors/?prequalification_status=%C3%BC",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_subcontractors: prequalification_status = 'no such text'",
   "path": "/api/v1/subcontractors/subcontractors/?prequalification_status=no%20such%20text",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_subcontractors: prequalification_status = '%'",
   "path": "/api/v1/subcontractors/subcontractors/?prequalification_status=%25",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_subcontractors: prequalification_status = ''",
   "path": "/api/v1/subcontractors/subcontractors/?prequalification_status=",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_subcontractors: trade_category = 'ü'",
   "path": "/api/v1/subcontractors/subcontractors/?trade_category=%C3%BC",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_subcontractors: trade_category = 'no such text'",
   "path": "/api/v1/subcontractors/subcontractors/?trade_category=no%20such%20text",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_subcontractors: trade_category = '%'",
   "path": "/api/v1/subcontractors/subcontractors/?trade_category=%25",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_subcontractors: trade_category = ''",
   "path": "/api/v1/subcontractors/subcontractors/?trade_category=",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_subcontractors: active_only on",
   "path": "/api/v1/subcontractors/subcontractors/?active_only=true",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_subcontractors: active_only off",
   "path": "/api/v1/subcontractors/subcontractors/?active_only=false",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_subcontractors: bad active_only='nothing'",
   "path": "/api/v1/subcontractors/subcontractors/?active_only=nothing",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_subcontractors: bad active_only=''",
   "path": "/api/v1/subcontractors/subcontractors/?active_only=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_subcontractors: second page of one",
   "path": "/api/v1/subcontractors/subcontractors/?limit=1&offset=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_subcontractors: behind the last page",
   "path": "/api/v1/subcontractors/subcontractors/?offset=100000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_subcontractors: an unknown parameter",
   "path": "/api/v1/subcontractors/subcontractors/?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_subcontractor: row 0",
   "path": "/api/v1/subcontractors/subcontractors/b17983f6-7b7d-5bf3-94b8-3065df2a86c5",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_subcontractor: row 1",
   "path": "/api/v1/subcontractors/subcontractors/d0c5f772-fcb8-5a49-b19a-37c83ba56507",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_subcontractor: row 2",
   "path": "/api/v1/subcontractors/subcontractors/f545e234-902e-5b1a-9740-0bc3ea660bee",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_subcontractor: row 3",
   "path": "/api/v1/subcontractors/subcontractors/c0597c88-59d0-55b0-b625-5a4fc2f81769",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_subcontractor: row 4",
   "path": "/api/v1/subcontractors/subcontractors/e72db8ad-0bc7-5e10-b179-1873b6239eef",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_subcontractor: an unknown id",
   "path": "/api/v1/subcontractors/subcontractors/c205e5f0-59f7-5ee6-a2f8-55af79a6c799",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_subcontractor: no id",
   "path": "/api/v1/subcontractors/subcontractors/nothing",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "get_subcontractor: an unknown parameter",
   "path": "/api/v1/subcontractors/subcontractors/b17983f6-7b7d-5bf3-94b8-3065df2a86c5?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_prequalifications: all rows",
   "path": "/api/v1/subcontractors/prequalifications/",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_prequalifications: subcontractor_id of a row",
   "path": "/api/v1/subcontractors/prequalifications/?subcontractor_id=b17983f6-7b7d-5bf3-94b8-3065df2a86c5",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_prequalifications: subcontractor_id of nothing",
   "path": "/api/v1/subcontractors/prequalifications/?subcontractor_id=63ab4b91-1ad7-52ba-9404-6f813f1d9941",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_prequalifications: bad subcontractor_id='nothing'",
   "path": "/api/v1/subcontractors/prequalifications/?subcontractor_id=nothing",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_prequalifications: bad subcontractor_id=''",
   "path": "/api/v1/subcontractors/prequalifications/?subcontractor_id=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_prequalifications: status = 'draft'",
   "path": "/api/v1/subcontractors/prequalifications/?status=draft",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_prequalifications: status = 'ü'",
   "path": "/api/v1/subcontractors/prequalifications/?status=%C3%BC",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_prequalifications: status = 'no such text'",
   "path": "/api/v1/subcontractors/prequalifications/?status=no%20such%20text",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_prequalifications: status = '%'",
   "path": "/api/v1/subcontractors/prequalifications/?status=%25",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_prequalifications: status = ''",
   "path": "/api/v1/subcontractors/prequalifications/?status=",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_prequalifications: an unknown parameter",
   "path": "/api/v1/subcontractors/prequalifications/?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_subcontractor_contacts: row 0",
   "path": "/api/v1/subcontractors/subcontractors/d2cefc5a-7b24-5c34-824c-0780fcd69903/contacts",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_subcontractor_contacts: row 1",
   "path": "/api/v1/subcontractors/subcontractors/49663763-f483-51ff-96f6-989b153cd720/contacts",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_subcontractor_contacts: row 2",
   "path": "/api/v1/subcontractors/subcontractors/aa6a184d-4d9a-5db2-a2cb-22468bd799b9/contacts",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_subcontractor_contacts: row 3",
   "path": "/api/v1/subcontractors/subcontractors/6dcd152c-e922-5942-8c25-66a5fd94dba6/contacts",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_subcontractor_contacts: row 4",
   "path": "/api/v1/subcontractors/subcontractors/ea49b15b-84ff-5f3d-a00f-a1230ce58616/contacts",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_subcontractor_contacts: an unknown id",
   "path": "/api/v1/subcontractors/subcontractors/3e79c95f-276a-5469-84f3-eec3a27192a2/contacts",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "list_subcontractor_contacts: no id",
   "path": "/api/v1/subcontractors/subcontractors/nothing/contacts",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "list_subcontractor_contacts: an unknown parameter",
   "path": "/api/v1/subcontractors/subcontractors/d2cefc5a-7b24-5c34-824c-0780fcd69903/contacts?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  }
 ]
}
""")
