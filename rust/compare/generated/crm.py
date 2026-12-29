"""Written by rust/port.py."""

from kit import written

ROWS, CASES = written(r"""
{
 "rows": {
  "oe_crm_account": [
   {
    "name": "0ü name shared",
    "industry": "0ü industry shared",
    "size_category": "sme",
    "country": "0ü country shared",
    "website": "0ü website shared",
    "primary_contact_id": "2e41bd41-cb28-59ae-9a48-7e7dec7d94bb",
    "description": "",
    "status": "active",
    "owner_user_id": "{ann}",
    "tags": "[]",
    "parent_account_id": null,
    "role": "general_contractor",
    "account_type": "0ü account_type shared",
    "market_segment": "0ü market_segment shared",
    "id": "bc08a59c-2738-5afe-b522-9763056f28aa",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "name": "1ü name shared",
    "industry": null,
    "size_category": "sme",
    "country": null,
    "website": null,
    "primary_contact_id": null,
    "description": "",
    "status": "active",
    "owner_user_id": null,
    "tags": "[]",
    "parent_account_id": null,
    "role": "general_contractor",
    "account_type": null,
    "market_segment": null,
    "id": "37a76047-40e9-5b21-a570-fd27f55f5f76",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "name": "2ü name shared",
    "industry": "",
    "size_category": "sme",
    "country": "",
    "website": "",
    "primary_contact_id": "a358362c-5a4d-5939-81bf-3e3f0884d568",
    "description": "",
    "status": "active",
    "owner_user_id": "{ann}",
    "tags": "[]",
    "parent_account_id": null,
    "role": "general_contractor",
    "account_type": "",
    "market_segment": "",
    "id": "f89bae78-25c4-54e7-b3f2-f0b91fb0a20e",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "name": "3ü name shared",
    "industry": "3ü industry shared",
    "size_category": "3ü size_category shared",
    "country": "3ü country shared",
    "website": "3ü website shared",
    "primary_contact_id": "74913efe-7f7b-5724-b425-a485a56eedbe",
    "description": "3ü description shared",
    "status": "3ü status shared",
    "owner_user_id": "{ben}",
    "tags": "[\"b\", \"ä\", \"\"]",
    "parent_account_id": null,
    "role": "3ü role shared",
    "account_type": "3ü account_type shared",
    "market_segment": "3ü market_segment shared",
    "id": "26bb3fc3-2a17-5da1-b067-1a8475640b9a",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "name": "4ü name shared",
    "industry": "4ü industry shared",
    "size_category": "4ü size_category shared",
    "country": "4ü country shared",
    "website": "4ü website shared",
    "primary_contact_id": "041ea30f-a28d-559a-983c-52868bce4f69",
    "description": "4ü description shared",
    "status": "4ü status shared",
    "owner_user_id": "{ann}",
    "tags": "[]",
    "parent_account_id": null,
    "role": "4ü role shared",
    "account_type": "4ü account_type shared",
    "market_segment": "4ü market_segment shared",
    "id": "a4dacaad-7e7f-5b86-b67b-eae4fc306396",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_crm_pipeline_stage": [
   {
    "code": "0ü code shared",
    "name": "0ü name shared",
    "display_order": 7,
    "default_probability_percent": 7,
    "is_final": true,
    "is_won": true,
    "is_lost": true,
    "color": "",
    "id": "a85b76fd-5df1-5b93-bd79-f31f27d85d45",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "code": "1ü code shared",
    "name": "1ü name shared",
    "display_order": 0,
    "default_probability_percent": 0,
    "is_final": false,
    "is_won": false,
    "is_lost": false,
    "color": "",
    "id": "b85faaee-0db1-5630-ac0f-6dd53e072a76",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "code": "2ü code shared",
    "name": "2ü name shared",
    "display_order": 0,
    "default_probability_percent": 0,
    "is_final": true,
    "is_won": true,
    "is_lost": true,
    "color": "",
    "id": "2eb5dcd3-03c6-54ae-a1f0-9e09260f8d83",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "code": "3ü code shared",
    "name": "3ü name shared",
    "display_order": 2147483647,
    "default_probability_percent": 2147483647,
    "is_final": false,
    "is_won": false,
    "is_lost": false,
    "color": "3ü color shared",
    "id": "dcccccfb-4ed3-5637-b1cc-362634b8c099",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "code": "4ü code shared",
    "name": "4ü name shared",
    "display_order": -3,
    "default_probability_percent": -3,
    "is_final": true,
    "is_won": true,
    "is_lost": true,
    "color": "4ü color shared",
    "id": "92ab9ae1-04cb-519a-a170-4e8ec462da99",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_crm_win_loss_reason": [
   {
    "code": "0ü code shared",
    "label": "0ü label shared",
    "category": "other",
    "is_win_reason": true,
    "is_loss_reason": true,
    "id": "5865815a-b5e9-5b02-8985-9fbc758f1559",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "code": "1ü code shared",
    "label": "1ü label shared",
    "category": "other",
    "is_win_reason": false,
    "is_loss_reason": false,
    "id": "89fa6fd3-33d8-51ed-a599-51dc6aa20093",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "code": "2ü code shared",
    "label": "2ü label shared",
    "category": "other",
    "is_win_reason": true,
    "is_loss_reason": true,
    "id": "0a4b9b5c-e660-51b3-8c81-a0b36635c551",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "code": "3ü code shared",
    "label": "3ü label shared",
    "category": "3ü category shared",
    "is_win_reason": false,
    "is_loss_reason": false,
    "id": "82ee3167-8b94-5f71-9cdd-2f85baf026d7",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "code": "4ü code shared",
    "label": "4ü label shared",
    "category": "4ü category shared",
    "is_win_reason": true,
    "is_loss_reason": true,
    "id": "03238250-8601-5b2d-b2bc-a89982c23505",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_crm_opportunity": [
   {
    "account_id": "bc08a59c-2738-5afe-b522-9763056f28aa",
    "title": "0ü title shared",
    "description": "",
    "estimated_value": {
     "decimal": "1.5"
    },
    "currency": "",
    "expected_close_date": "2026-12-01",
    "probability_percent": 7,
    "stage_id": "a85b76fd-5df1-5b93-bd79-f31f27d85d45",
    "weighted_value": {
     "decimal": "1.5"
    },
    "source": "inbound",
    "owner_user_id": "{ann}",
    "status": "open",
    "won_at": "0ü won_at shared",
    "lost_at": "0ü lost_at shared",
    "lost_reason_code": "5865815a-b5e9-5b02-8985-9fbc758f1559",
    "notes": "",
    "primary_contact_id": "2e41bd41-cb28-59ae-9a48-7e7dec7d94bb",
    "project_id": "{shared}",
    "competitor_names": "[]",
    "id": "ba2e39dd-7b7e-53de-aa76-16044fa71776",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "account_id": "37a76047-40e9-5b21-a570-fd27f55f5f76",
    "title": "1ü title shared",
    "description": "",
    "estimated_value": {
     "decimal": "0"
    },
    "currency": "",
    "expected_close_date": null,
    "probability_percent": 0,
    "stage_id": "b85faaee-0db1-5630-ac0f-6dd53e072a76",
    "weighted_value": {
     "decimal": "0"
    },
    "source": "inbound",
    "owner_user_id": null,
    "status": "open",
    "won_at": null,
    "lost_at": null,
    "lost_reason_code": null,
    "notes": "",
    "primary_contact_id": null,
    "project_id": null,
    "competitor_names": "[]",
    "id": "dbf7deb2-0b00-55df-b98e-67d062cd67d2",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "account_id": "f89bae78-25c4-54e7-b3f2-f0b91fb0a20e",
    "title": "2ü title shared",
    "description": "",
    "estimated_value": {
     "decimal": "0"
    },
    "currency": "",
    "expected_close_date": "2026-12-03",
    "probability_percent": 0,
    "stage_id": "2eb5dcd3-03c6-54ae-a1f0-9e09260f8d83",
    "weighted_value": {
     "decimal": "0"
    },
    "source": "inbound",
    "owner_user_id": "{ann}",
    "status": "open",
    "won_at": "",
    "lost_at": "",
    "lost_reason_code": "0a4b9b5c-e660-51b3-8c81-a0b36635c551",
    "notes": "",
    "primary_contact_id": "a358362c-5a4d-5939-81bf-3e3f0884d568",
    "project_id": "{shared}",
    "competitor_names": "[]",
    "id": "c5fce7c6-8605-5e12-9200-dbde72dd79d1",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "account_id": "26bb3fc3-2a17-5da1-b067-1a8475640b9a",
    "title": "3ü title shared",
    "description": "3ü description shared",
    "estimated_value": {
     "decimal": "9999999999999999"
    },
    "currency": "3ü curre",
    "expected_close_date": "2026-12-04",
    "probability_percent": 2147483647,
    "stage_id": "dcccccfb-4ed3-5637-b1cc-362634b8c099",
    "weighted_value": {
     "decimal": "9999999999999999"
    },
    "source": "3ü source shared",
    "owner_user_id": "{ben}",
    "status": "3ü status shared",
    "won_at": "3ü won_at shared",
    "lost_at": "3ü lost_at shared",
    "lost_reason_code": "82ee3167-8b94-5f71-9cdd-2f85baf026d7",
    "notes": "3ü notes shared",
    "primary_contact_id": "74913efe-7f7b-5724-b425-a485a56eedbe",
    "project_id": "{shared}",
    "competitor_names": "[\"b\", \"ä\", \"\"]",
    "id": "d5a35d0f-b21a-5aa7-81b4-e13ba47fd2fe",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "account_id": "a4dacaad-7e7f-5b86-b67b-eae4fc306396",
    "title": "4ü title shared",
    "description": "4ü description shared",
    "estimated_value": {
     "decimal": "-0.01"
    },
    "currency": "4ü curre",
    "expected_close_date": "2026-12-05",
    "probability_percent": -3,
    "stage_id": "92ab9ae1-04cb-519a-a170-4e8ec462da99",
    "weighted_value": {
     "decimal": "-0.01"
    },
    "source": "4ü source shared",
    "owner_user_id": "{ann}",
    "status": "4ü status shared",
    "won_at": "4ü won_at shared",
    "lost_at": "4ü lost_at shared",
    "lost_reason_code": "03238250-8601-5b2d-b2bc-a89982c23505",
    "notes": "4ü notes shared",
    "primary_contact_id": "041ea30f-a28d-559a-983c-52868bce4f69",
    "project_id": "{shared}",
    "competitor_names": "[]",
    "id": "0f2010f2-f42b-544b-a82a-15abe5e44c88",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_crm_lead": [
   {
    "account_id": "bc08a59c-2738-5afe-b522-9763056f28aa",
    "contact_name": "0ü contact_name shared",
    "contact_email": "0ü contact_email shared",
    "contact_phone": "0ü contact_phone shared",
    "source": "inbound",
    "status": "new",
    "assigned_to": "{ann}",
    "qualification_notes": "",
    "qualified_at": "0ü qualified_at shared",
    "converted_at": "0ü converted_at shared",
    "converted_opportunity_id": "ba2e39dd-7b7e-53de-aa76-16044fa71776",
    "id": "2cc1c5b2-ea87-595b-9eb0-f40f49ed6df1",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "account_id": null,
    "contact_name": "1ü contact_name shared",
    "contact_email": null,
    "contact_phone": null,
    "source": "inbound",
    "status": "new",
    "assigned_to": null,
    "qualification_notes": "",
    "qualified_at": null,
    "converted_at": null,
    "converted_opportunity_id": null,
    "id": "81b98244-23d0-5d9a-8061-d1aa0b3734ec",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "account_id": "f89bae78-25c4-54e7-b3f2-f0b91fb0a20e",
    "contact_name": "2ü contact_name shared",
    "contact_email": "",
    "contact_phone": "",
    "source": "inbound",
    "status": "new",
    "assigned_to": "{ann}",
    "qualification_notes": "",
    "qualified_at": "",
    "converted_at": "",
    "converted_opportunity_id": "c5fce7c6-8605-5e12-9200-dbde72dd79d1",
    "id": "5ca166c3-f463-54a3-8f71-752424ca6450",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "account_id": "26bb3fc3-2a17-5da1-b067-1a8475640b9a",
    "contact_name": "3ü contact_name shared",
    "contact_email": "3ü contact_email shared",
    "contact_phone": "3ü contact_phone shared",
    "source": "3ü source shared",
    "status": "3ü status shared",
    "assigned_to": "{ben}",
    "qualification_notes": "3ü qualification_notes shared",
    "qualified_at": "3ü qualified_at shared",
    "converted_at": "3ü converted_at shared",
    "converted_opportunity_id": "d5a35d0f-b21a-5aa7-81b4-e13ba47fd2fe",
    "id": "9ab424df-412d-5e23-8d25-b0c7a0582197",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "account_id": "a4dacaad-7e7f-5b86-b67b-eae4fc306396",
    "contact_name": "4ü contact_name shared",
    "contact_email": "4ü contact_email shared",
    "contact_phone": "4ü contact_phone shared",
    "source": "4ü source shared",
    "status": "4ü status shared",
    "assigned_to": "{ann}",
    "qualification_notes": "4ü qualification_notes shared",
    "qualified_at": "4ü qualified_at shared",
    "converted_at": "4ü converted_at shared",
    "converted_opportunity_id": "0f2010f2-f42b-544b-a82a-15abe5e44c88",
    "id": "a462e5b6-9d4e-5778-84b6-c6c2beca035e",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_crm_activity": [
   {
    "owner_user_id": "{ann}",
    "account_id": "bc08a59c-2738-5afe-b522-9763056f28aa",
    "opportunity_id": "ba2e39dd-7b7e-53de-aa76-16044fa71776",
    "lead_id": "2cc1c5b2-ea87-595b-9eb0-f40f49ed6df1",
    "assigned_user_id": "{ann}",
    "kind": "note",
    "subject": "",
    "body": "",
    "due_at": "0ü due_at shared",
    "completed_at": "0ü completed_at shared",
    "outcome": "0ü outcome shared",
    "external_calendar_event_id": "0ü external_calendar_event_id shared",
    "id": "cb63bbfa-c321-5819-a812-8cc640f2c22f",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "owner_user_id": null,
    "account_id": null,
    "opportunity_id": null,
    "lead_id": null,
    "assigned_user_id": null,
    "kind": "note",
    "subject": "",
    "body": "",
    "due_at": null,
    "completed_at": null,
    "outcome": null,
    "external_calendar_event_id": null,
    "id": "4cac96e2-5e46-51c9-aeea-ca5598ef4bfd",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "owner_user_id": "{ann}",
    "account_id": "f89bae78-25c4-54e7-b3f2-f0b91fb0a20e",
    "opportunity_id": "c5fce7c6-8605-5e12-9200-dbde72dd79d1",
    "lead_id": "5ca166c3-f463-54a3-8f71-752424ca6450",
    "assigned_user_id": "{ann}",
    "kind": "note",
    "subject": "",
    "body": "",
    "due_at": "",
    "completed_at": "",
    "outcome": "",
    "external_calendar_event_id": "",
    "id": "7196f265-45b6-51ec-91e6-679495ed6cdd",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "owner_user_id": "{ben}",
    "account_id": "26bb3fc3-2a17-5da1-b067-1a8475640b9a",
    "opportunity_id": "d5a35d0f-b21a-5aa7-81b4-e13ba47fd2fe",
    "lead_id": "9ab424df-412d-5e23-8d25-b0c7a0582197",
    "assigned_user_id": "{ben}",
    "kind": "3ü kind shared",
    "subject": "3ü subject shared",
    "body": "3ü body shared",
    "due_at": "3ü due_at shared",
    "completed_at": "3ü completed_at shared",
    "outcome": "3ü outcome shared",
    "external_calendar_event_id": "3ü external_calendar_event_id shared",
    "id": "f6fc4f49-94c3-573d-9209-562e1a503078",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "owner_user_id": "{ann}",
    "account_id": "a4dacaad-7e7f-5b86-b67b-eae4fc306396",
    "opportunity_id": "0f2010f2-f42b-544b-a82a-15abe5e44c88",
    "lead_id": "a462e5b6-9d4e-5778-84b6-c6c2beca035e",
    "assigned_user_id": "{ann}",
    "kind": "4ü kind shared",
    "subject": "4ü subject shared",
    "body": "4ü body shared",
    "due_at": "4ü due_at shared",
    "completed_at": "4ü completed_at shared",
    "outcome": "4ü outcome shared",
    "external_calendar_event_id": "4ü external_calendar_event_id shared",
    "id": "042d077f-a032-5bed-b24c-fe1ff5d3bb57",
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
   "name": "list_accounts: all rows",
   "path": "/api/v1/crm/accounts/",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_accounts: industry = '0ü industry shared'",
   "path": "/api/v1/crm/accounts/?industry=0%C3%BC%20industry%20shared",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_accounts: industry = 'ü'",
   "path": "/api/v1/crm/accounts/?industry=%C3%BC",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_accounts: industry = 'no such text'",
   "path": "/api/v1/crm/accounts/?industry=no%20such%20text",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_accounts: industry = '%'",
   "path": "/api/v1/crm/accounts/?industry=%25",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_accounts: industry = ''",
   "path": "/api/v1/crm/accounts/?industry=",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_accounts: owner_user_id of a row",
   "path": "/api/v1/crm/accounts/?owner_user_id={ann}",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_accounts: owner_user_id of nothing",
   "path": "/api/v1/crm/accounts/?owner_user_id=63ab4b91-1ad7-52ba-9404-6f813f1d9941",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_accounts: bad owner_user_id='nothing'",
   "path": "/api/v1/crm/accounts/?owner_user_id=nothing",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_accounts: bad owner_user_id=''",
   "path": "/api/v1/crm/accounts/?owner_user_id=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_accounts: status = 'active'",
   "path": "/api/v1/crm/accounts/?status=active",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_accounts: status = 'ü'",
   "path": "/api/v1/crm/accounts/?status=%C3%BC",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_accounts: status = 'no such text'",
   "path": "/api/v1/crm/accounts/?status=no%20such%20text",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_accounts: status = '%'",
   "path": "/api/v1/crm/accounts/?status=%25",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_accounts: status = ''",
   "path": "/api/v1/crm/accounts/?status=",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_accounts: offset = 0",
   "path": "/api/v1/crm/accounts/?offset=0",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_accounts: offset = 2",
   "path": "/api/v1/crm/accounts/?offset=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_accounts: offset = 1000",
   "path": "/api/v1/crm/accounts/?offset=1000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_accounts: bad offset='-1'",
   "path": "/api/v1/crm/accounts/?offset=-1",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_accounts: bad offset='x'",
   "path": "/api/v1/crm/accounts/?offset=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_accounts: bad offset='1.5'",
   "path": "/api/v1/crm/accounts/?offset=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_accounts: bad offset=''",
   "path": "/api/v1/crm/accounts/?offset=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_accounts: limit = 1",
   "path": "/api/v1/crm/accounts/?limit=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_accounts: limit = 2",
   "path": "/api/v1/crm/accounts/?limit=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_accounts: limit = 200",
   "path": "/api/v1/crm/accounts/?limit=200",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_accounts: bad limit='0'",
   "path": "/api/v1/crm/accounts/?limit=0",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_accounts: bad limit='201'",
   "path": "/api/v1/crm/accounts/?limit=201",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_accounts: bad limit='x'",
   "path": "/api/v1/crm/accounts/?limit=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_accounts: bad limit='1.5'",
   "path": "/api/v1/crm/accounts/?limit=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_accounts: bad limit=''",
   "path": "/api/v1/crm/accounts/?limit=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_accounts: second page of one",
   "path": "/api/v1/crm/accounts/?limit=1&offset=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_accounts: behind the last page",
   "path": "/api/v1/crm/accounts/?offset=100000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_accounts: an unknown parameter",
   "path": "/api/v1/crm/accounts/?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_account: row 0",
   "path": "/api/v1/crm/accounts/bc08a59c-2738-5afe-b522-9763056f28aa",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_account: row 1",
   "path": "/api/v1/crm/accounts/37a76047-40e9-5b21-a570-fd27f55f5f76",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_account: row 2",
   "path": "/api/v1/crm/accounts/f89bae78-25c4-54e7-b3f2-f0b91fb0a20e",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_account: row 3",
   "path": "/api/v1/crm/accounts/26bb3fc3-2a17-5da1-b067-1a8475640b9a",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_account: row 4",
   "path": "/api/v1/crm/accounts/a4dacaad-7e7f-5b86-b67b-eae4fc306396",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_account: an unknown id",
   "path": "/api/v1/crm/accounts/a76266f9-7e0b-51e0-bf53-1c0f1564f227",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_account: no id",
   "path": "/api/v1/crm/accounts/nothing",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "get_account: an unknown parameter",
   "path": "/api/v1/crm/accounts/bc08a59c-2738-5afe-b522-9763056f28aa?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_activities: all rows",
   "path": "/api/v1/crm/activities/",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_activities: owner_user_id of a row",
   "path": "/api/v1/crm/activities/?owner_user_id={ann}",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_activities: owner_user_id of nothing",
   "path": "/api/v1/crm/activities/?owner_user_id=63ab4b91-1ad7-52ba-9404-6f813f1d9941",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_activities: bad owner_user_id='nothing'",
   "path": "/api/v1/crm/activities/?owner_user_id=nothing",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_activities: bad owner_user_id=''",
   "path": "/api/v1/crm/activities/?owner_user_id=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_activities: opportunity_id of a row",
   "path": "/api/v1/crm/activities/?opportunity_id=ba2e39dd-7b7e-53de-aa76-16044fa71776",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_activities: opportunity_id of nothing",
   "path": "/api/v1/crm/activities/?opportunity_id=63ab4b91-1ad7-52ba-9404-6f813f1d9941",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_activities: bad opportunity_id='nothing'",
   "path": "/api/v1/crm/activities/?opportunity_id=nothing",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_activities: bad opportunity_id=''",
   "path": "/api/v1/crm/activities/?opportunity_id=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_activities: account_id of a row",
   "path": "/api/v1/crm/activities/?account_id=bc08a59c-2738-5afe-b522-9763056f28aa",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_activities: account_id of nothing",
   "path": "/api/v1/crm/activities/?account_id=63ab4b91-1ad7-52ba-9404-6f813f1d9941",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_activities: bad account_id='nothing'",
   "path": "/api/v1/crm/activities/?account_id=nothing",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_activities: bad account_id=''",
   "path": "/api/v1/crm/activities/?account_id=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_activities: lead_id of a row",
   "path": "/api/v1/crm/activities/?lead_id=2cc1c5b2-ea87-595b-9eb0-f40f49ed6df1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_activities: lead_id of nothing",
   "path": "/api/v1/crm/activities/?lead_id=63ab4b91-1ad7-52ba-9404-6f813f1d9941",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_activities: bad lead_id='nothing'",
   "path": "/api/v1/crm/activities/?lead_id=nothing",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_activities: bad lead_id=''",
   "path": "/api/v1/crm/activities/?lead_id=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_activities: kind = 'note'",
   "path": "/api/v1/crm/activities/?kind=note",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_activities: kind = 'ü'",
   "path": "/api/v1/crm/activities/?kind=%C3%BC",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_activities: kind = 'no such text'",
   "path": "/api/v1/crm/activities/?kind=no%20such%20text",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_activities: kind = '%'",
   "path": "/api/v1/crm/activities/?kind=%25",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_activities: kind = ''",
   "path": "/api/v1/crm/activities/?kind=",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_activities: due_before = 'ü'",
   "path": "/api/v1/crm/activities/?due_before=%C3%BC",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_activities: due_before = 'no such text'",
   "path": "/api/v1/crm/activities/?due_before=no%20such%20text",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_activities: due_before = '%'",
   "path": "/api/v1/crm/activities/?due_before=%25",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_activities: due_before = ''",
   "path": "/api/v1/crm/activities/?due_before=",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_activities: offset = 0",
   "path": "/api/v1/crm/activities/?offset=0",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_activities: offset = 2",
   "path": "/api/v1/crm/activities/?offset=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_activities: offset = 1000",
   "path": "/api/v1/crm/activities/?offset=1000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_activities: bad offset='-1'",
   "path": "/api/v1/crm/activities/?offset=-1",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_activities: bad offset='x'",
   "path": "/api/v1/crm/activities/?offset=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_activities: bad offset='1.5'",
   "path": "/api/v1/crm/activities/?offset=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_activities: bad offset=''",
   "path": "/api/v1/crm/activities/?offset=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_activities: limit = 1",
   "path": "/api/v1/crm/activities/?limit=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_activities: limit = 2",
   "path": "/api/v1/crm/activities/?limit=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_activities: limit = 200",
   "path": "/api/v1/crm/activities/?limit=200",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_activities: bad limit='0'",
   "path": "/api/v1/crm/activities/?limit=0",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_activities: bad limit='201'",
   "path": "/api/v1/crm/activities/?limit=201",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_activities: bad limit='x'",
   "path": "/api/v1/crm/activities/?limit=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_activities: bad limit='1.5'",
   "path": "/api/v1/crm/activities/?limit=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_activities: bad limit=''",
   "path": "/api/v1/crm/activities/?limit=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_activities: second page of one",
   "path": "/api/v1/crm/activities/?limit=1&offset=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_activities: behind the last page",
   "path": "/api/v1/crm/activities/?offset=100000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_activities: an unknown parameter",
   "path": "/api/v1/crm/activities/?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_opportunities: all rows",
   "path": "/api/v1/crm/opportunities/",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_opportunities: owner_user_id of a row",
   "path": "/api/v1/crm/opportunities/?owner_user_id={ann}",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_opportunities: owner_user_id of nothing",
   "path": "/api/v1/crm/opportunities/?owner_user_id=63ab4b91-1ad7-52ba-9404-6f813f1d9941",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_opportunities: bad owner_user_id='nothing'",
   "path": "/api/v1/crm/opportunities/?owner_user_id=nothing",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_opportunities: bad owner_user_id=''",
   "path": "/api/v1/crm/opportunities/?owner_user_id=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_opportunities: stage_id of a row",
   "path": "/api/v1/crm/opportunities/?stage_id=a85b76fd-5df1-5b93-bd79-f31f27d85d45",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_opportunities: stage_id of nothing",
   "path": "/api/v1/crm/opportunities/?stage_id=63ab4b91-1ad7-52ba-9404-6f813f1d9941",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_opportunities: bad stage_id='nothing'",
   "path": "/api/v1/crm/opportunities/?stage_id=nothing",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_opportunities: bad stage_id=''",
   "path": "/api/v1/crm/opportunities/?stage_id=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_opportunities: status = 'open'",
   "path": "/api/v1/crm/opportunities/?status=open",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_opportunities: status = 'ü'",
   "path": "/api/v1/crm/opportunities/?status=%C3%BC",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_opportunities: status = 'no such text'",
   "path": "/api/v1/crm/opportunities/?status=no%20such%20text",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_opportunities: status = '%'",
   "path": "/api/v1/crm/opportunities/?status=%25",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_opportunities: status = ''",
   "path": "/api/v1/crm/opportunities/?status=",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_opportunities: account_id of a row",
   "path": "/api/v1/crm/opportunities/?account_id=bc08a59c-2738-5afe-b522-9763056f28aa",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_opportunities: account_id of nothing",
   "path": "/api/v1/crm/opportunities/?account_id=63ab4b91-1ad7-52ba-9404-6f813f1d9941",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_opportunities: bad account_id='nothing'",
   "path": "/api/v1/crm/opportunities/?account_id=nothing",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_opportunities: bad account_id=''",
   "path": "/api/v1/crm/opportunities/?account_id=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_opportunities: offset = 0",
   "path": "/api/v1/crm/opportunities/?offset=0",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_opportunities: offset = 2",
   "path": "/api/v1/crm/opportunities/?offset=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_opportunities: offset = 1000",
   "path": "/api/v1/crm/opportunities/?offset=1000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_opportunities: bad offset='-1'",
   "path": "/api/v1/crm/opportunities/?offset=-1",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_opportunities: bad offset='x'",
   "path": "/api/v1/crm/opportunities/?offset=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_opportunities: bad offset='1.5'",
   "path": "/api/v1/crm/opportunities/?offset=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_opportunities: bad offset=''",
   "path": "/api/v1/crm/opportunities/?offset=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_opportunities: limit = 1",
   "path": "/api/v1/crm/opportunities/?limit=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_opportunities: limit = 2",
   "path": "/api/v1/crm/opportunities/?limit=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_opportunities: limit = 200",
   "path": "/api/v1/crm/opportunities/?limit=200",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_opportunities: bad limit='0'",
   "path": "/api/v1/crm/opportunities/?limit=0",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_opportunities: bad limit='201'",
   "path": "/api/v1/crm/opportunities/?limit=201",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_opportunities: bad limit='x'",
   "path": "/api/v1/crm/opportunities/?limit=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_opportunities: bad limit='1.5'",
   "path": "/api/v1/crm/opportunities/?limit=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_opportunities: bad limit=''",
   "path": "/api/v1/crm/opportunities/?limit=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_opportunities: second page of one",
   "path": "/api/v1/crm/opportunities/?limit=1&offset=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_opportunities: behind the last page",
   "path": "/api/v1/crm/opportunities/?offset=100000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_opportunities: an unknown parameter",
   "path": "/api/v1/crm/opportunities/?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_reasons: all rows",
   "path": "/api/v1/crm/win-loss-reasons/",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_reasons: an unknown parameter",
   "path": "/api/v1/crm/win-loss-reasons/?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  }
 ]
}
""")
