"""Written by rust/port.py."""

from kit import written

ROWS, CASES = written(r"""
{
 "rows": {
  "oe_reporting_kpi_snapshot": [
   {
    "project_id": "{shared}",
    "snapshot_date": "2026-12-01",
    "cpi": "0ü cpi shared",
    "spi": "0ü spi shared",
    "budget_consumed_pct": "0ü budget_consumed_p",
    "open_defects": 7,
    "open_observations": 7,
    "schedule_progress_pct": "0ü schedule_progress",
    "open_rfis": 7,
    "open_submittals": 7,
    "risk_score_avg": "0ü risk_score_avg sh",
    "metadata": "{}",
    "id": "f9a06ee3-04eb-53bb-afa0-9349a456e694",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "snapshot_date": "2026-12-02",
    "cpi": null,
    "spi": null,
    "budget_consumed_pct": null,
    "open_defects": 0,
    "open_observations": 0,
    "schedule_progress_pct": null,
    "open_rfis": 0,
    "open_submittals": 0,
    "risk_score_avg": null,
    "metadata": "{}",
    "id": "95d0a8a1-8614-5e45-a1de-5f4d1cddeeca",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "snapshot_date": "2026-12-03",
    "cpi": "",
    "spi": "",
    "budget_consumed_pct": "",
    "open_defects": 0,
    "open_observations": 0,
    "schedule_progress_pct": "",
    "open_rfis": 0,
    "open_submittals": 0,
    "risk_score_avg": "",
    "metadata": "{}",
    "id": "5e038f82-d91a-58cf-90f3-c1ead52573c4",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "snapshot_date": "2026-12-04",
    "cpi": "3ü cpi shared",
    "spi": "3ü spi shared",
    "budget_consumed_pct": "3ü budget_consumed_p",
    "open_defects": 2147483647,
    "open_observations": 2147483647,
    "schedule_progress_pct": "3ü schedule_progress",
    "open_rfis": 2147483647,
    "open_submittals": 2147483647,
    "risk_score_avg": "3ü risk_score_avg sh",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "7b8d9253-cd4f-5fcf-b093-557d9974404b",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "snapshot_date": "2026-12-05",
    "cpi": "4ü cpi shared",
    "spi": "4ü spi shared",
    "budget_consumed_pct": "4ü budget_consumed_p",
    "open_defects": -3,
    "open_observations": -3,
    "schedule_progress_pct": "4ü schedule_progress",
    "open_rfis": -3,
    "open_submittals": -3,
    "risk_score_avg": "4ü risk_score_avg sh",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "868110c5-1a31-5a59-93d6-bbb22da67f79",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "snapshot_date": "2026-12-01",
    "cpi": "0ü cpi own",
    "spi": "0ü spi own",
    "budget_consumed_pct": "0ü budget_consumed_p",
    "open_defects": 7,
    "open_observations": 7,
    "schedule_progress_pct": "0ü schedule_progress",
    "open_rfis": 7,
    "open_submittals": 7,
    "risk_score_avg": "0ü risk_score_avg ow",
    "metadata": "{}",
    "id": "20c28985-c6e1-5889-b21a-36f45fe35754",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "snapshot_date": "2026-12-02",
    "cpi": null,
    "spi": null,
    "budget_consumed_pct": null,
    "open_defects": 0,
    "open_observations": 0,
    "schedule_progress_pct": null,
    "open_rfis": 0,
    "open_submittals": 0,
    "risk_score_avg": null,
    "metadata": "{}",
    "id": "6aed8a66-96ac-5f0b-b973-2ce6f582ba10",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "snapshot_date": "2026-12-03",
    "cpi": "",
    "spi": "",
    "budget_consumed_pct": "",
    "open_defects": 0,
    "open_observations": 0,
    "schedule_progress_pct": "",
    "open_rfis": 0,
    "open_submittals": 0,
    "risk_score_avg": "",
    "metadata": "{}",
    "id": "e32f9c03-2143-5dd9-8f03-c84cf00e6e5f",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "snapshot_date": "2026-12-04",
    "cpi": "3ü cpi own",
    "spi": "3ü spi own",
    "budget_consumed_pct": "3ü budget_consumed_p",
    "open_defects": 2147483647,
    "open_observations": 2147483647,
    "schedule_progress_pct": "3ü schedule_progress",
    "open_rfis": 2147483647,
    "open_submittals": 2147483647,
    "risk_score_avg": "3ü risk_score_avg ow",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "b3f88ab9-ddc4-5fff-934e-245348f2c973",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{own}",
    "snapshot_date": "2026-12-05",
    "cpi": "4ü cpi own",
    "spi": "4ü spi own",
    "budget_consumed_pct": "4ü budget_consumed_p",
    "open_defects": -3,
    "open_observations": -3,
    "schedule_progress_pct": "4ü schedule_progress",
    "open_rfis": -3,
    "open_submittals": -3,
    "risk_score_avg": "4ü risk_score_avg ow",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "a2f51755-f75c-55bb-b395-8fa114392f5c",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "snapshot_date": "2026-12-01",
    "cpi": "0ü cpi foreign",
    "spi": "0ü spi foreign",
    "budget_consumed_pct": "0ü budget_consumed_p",
    "open_defects": 7,
    "open_observations": 7,
    "schedule_progress_pct": "0ü schedule_progress",
    "open_rfis": 7,
    "open_submittals": 7,
    "risk_score_avg": "0ü risk_score_avg fo",
    "metadata": "{}",
    "id": "6a0f5d72-f37a-53ab-b341-e0ecccbe70d1",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "snapshot_date": "2026-12-02",
    "cpi": null,
    "spi": null,
    "budget_consumed_pct": null,
    "open_defects": 0,
    "open_observations": 0,
    "schedule_progress_pct": null,
    "open_rfis": 0,
    "open_submittals": 0,
    "risk_score_avg": null,
    "metadata": "{}",
    "id": "a5601cd8-f8ec-55fe-a500-9acfe747feaa",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "snapshot_date": "2026-12-03",
    "cpi": "",
    "spi": "",
    "budget_consumed_pct": "",
    "open_defects": 0,
    "open_observations": 0,
    "schedule_progress_pct": "",
    "open_rfis": 0,
    "open_submittals": 0,
    "risk_score_avg": "",
    "metadata": "{}",
    "id": "955b025b-0fc5-50f2-b287-d458640eb101",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "snapshot_date": "2026-12-04",
    "cpi": "3ü cpi foreign",
    "spi": "3ü spi foreign",
    "budget_consumed_pct": "3ü budget_consumed_p",
    "open_defects": 2147483647,
    "open_observations": 2147483647,
    "schedule_progress_pct": "3ü schedule_progress",
    "open_rfis": 2147483647,
    "open_submittals": 2147483647,
    "risk_score_avg": "3ü risk_score_avg fo",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "e794a828-0c4f-5833-976e-55de89045991",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "snapshot_date": "2026-12-05",
    "cpi": "4ü cpi foreign",
    "spi": "4ü spi foreign",
    "budget_consumed_pct": "4ü budget_consumed_p",
    "open_defects": -3,
    "open_observations": -3,
    "schedule_progress_pct": "4ü schedule_progress",
    "open_rfis": -3,
    "open_submittals": -3,
    "risk_score_avg": "4ü risk_score_avg fo",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "4db49863-990c-5c66-a4f6-0c714c172106",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "snapshot_date": "2026-12-01",
    "cpi": "0ü cpi archived",
    "spi": "0ü spi archived",
    "budget_consumed_pct": "0ü budget_consumed_p",
    "open_defects": 7,
    "open_observations": 7,
    "schedule_progress_pct": "0ü schedule_progress",
    "open_rfis": 7,
    "open_submittals": 7,
    "risk_score_avg": "0ü risk_score_avg ar",
    "metadata": "{}",
    "id": "555ded4b-3101-5f56-bb88-9dc2b5136d6e",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "snapshot_date": "2026-12-02",
    "cpi": null,
    "spi": null,
    "budget_consumed_pct": null,
    "open_defects": 0,
    "open_observations": 0,
    "schedule_progress_pct": null,
    "open_rfis": 0,
    "open_submittals": 0,
    "risk_score_avg": null,
    "metadata": "{}",
    "id": "350dffcd-ab15-54a1-944a-72495bf9939d",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "snapshot_date": "2026-12-03",
    "cpi": "",
    "spi": "",
    "budget_consumed_pct": "",
    "open_defects": 0,
    "open_observations": 0,
    "schedule_progress_pct": "",
    "open_rfis": 0,
    "open_submittals": 0,
    "risk_score_avg": "",
    "metadata": "{}",
    "id": "4aabea88-188d-5837-90c7-fd32a58fac12",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "snapshot_date": "2026-12-04",
    "cpi": "3ü cpi archived",
    "spi": "3ü spi archived",
    "budget_consumed_pct": "3ü budget_consumed_p",
    "open_defects": 2147483647,
    "open_observations": 2147483647,
    "schedule_progress_pct": "3ü schedule_progress",
    "open_rfis": 2147483647,
    "open_submittals": 2147483647,
    "risk_score_avg": "3ü risk_score_avg ar",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "ed056e6e-6c5c-5541-bd86-809ee016ff88",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "snapshot_date": "2026-12-05",
    "cpi": "4ü cpi archived",
    "spi": "4ü spi archived",
    "budget_consumed_pct": "4ü budget_consumed_p",
    "open_defects": -3,
    "open_observations": -3,
    "schedule_progress_pct": "4ü schedule_progress",
    "open_rfis": -3,
    "open_submittals": -3,
    "risk_score_avg": "4ü risk_score_avg ar",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "7df292be-01b8-51ab-a091-65de5c3275b2",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_reporting_generated": [
   {
    "project_id": "{shared}",
    "template_id": "92725a8c-fb5a-540f-ae69-cc9f18f6bfb4",
    "report_type": "0ü report_type shared",
    "title": "0ü title shared",
    "generated_at": "0ü generated_at shared",
    "generated_by": "22ca3fc8-35be-5eae-b7fc-abc49585d05e",
    "format": "pdf",
    "storage_key": "0ü storage_key shared",
    "currency": "0ü ",
    "data_snapshot": "{}",
    "metadata": "{}",
    "published_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "published_by": "29d1140a-0945-584f-ba98-cb368fe6b015",
    "id": "7c53e3e7-1af5-5b17-8278-4360daba3b76",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "template_id": null,
    "report_type": "1ü report_type shared",
    "title": "1ü title shared",
    "generated_at": "1ü generated_at shared",
    "generated_by": null,
    "format": "pdf",
    "storage_key": null,
    "currency": null,
    "data_snapshot": null,
    "metadata": "{}",
    "published_at": null,
    "published_by": null,
    "id": "b221496d-ac3a-5888-a311-9638bff85141",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "template_id": "7d1ceb9e-c8a1-5f95-af92-84e14424404d",
    "report_type": "2ü report_type shared",
    "title": "2ü title shared",
    "generated_at": "2ü generated_at shared",
    "generated_by": "69e09a0a-7cff-5807-b08c-6fc11d4376f2",
    "format": "pdf",
    "storage_key": "",
    "currency": "",
    "data_snapshot": "{}",
    "metadata": "{}",
    "published_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "published_by": "062c6e56-9b7a-528c-bf1e-5223234e7be5",
    "id": "8cbb28d7-3ead-58b4-a775-8de2b4775f17",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "template_id": "4a13f8b1-4150-53f3-9e98-ba7cd9ff1d04",
    "report_type": "3ü report_type shared",
    "title": "3ü title shared",
    "generated_at": "3ü generated_at shared",
    "generated_by": "5cdbc832-e729-5d32-8b63-f844b3fb442c",
    "format": "3ü format shared",
    "storage_key": "3ü storage_key shared",
    "currency": "3ü ",
    "data_snapshot": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "published_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "published_by": "130625c2-4c07-58dc-a8a1-90ac3703a5f4",
    "id": "ad9dedfd-80b2-5ca8-a341-14831feb79cd",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "template_id": "7f0d945d-4374-5a5a-9ff9-3aa872eb0c9e",
    "report_type": "4ü report_type shared",
    "title": "4ü title shared",
    "generated_at": "4ü generated_at shared",
    "generated_by": "8b33468c-011e-5cf0-be60-41738db15a5e",
    "format": "4ü format shared",
    "storage_key": "4ü storage_key shared",
    "currency": "4ü ",
    "data_snapshot": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "published_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "published_by": "09663acc-aaae-530f-8673-1ebfb0c55e30",
    "id": "0bd2ba98-14d0-532b-bd77-690ed5acb80b",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "template_id": "861a7501-f2e3-5e00-a0a6-0dc3a7d93694",
    "report_type": "0ü report_type own",
    "title": "0ü title own",
    "generated_at": "0ü generated_at own",
    "generated_by": "21b554bb-959d-5a01-b600-5a636d431e2e",
    "format": "pdf",
    "storage_key": "0ü storage_key own",
    "currency": "0ü ",
    "data_snapshot": "{}",
    "metadata": "{}",
    "published_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "published_by": "34023bae-18e6-5331-aaa1-d654dd6dbaa5",
    "id": "48c8e1b0-5440-5b36-aea0-5e415bd7ee88",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "template_id": null,
    "report_type": "1ü report_type own",
    "title": "1ü title own",
    "generated_at": "1ü generated_at own",
    "generated_by": null,
    "format": "pdf",
    "storage_key": null,
    "currency": null,
    "data_snapshot": null,
    "metadata": "{}",
    "published_at": null,
    "published_by": null,
    "id": "af61016a-4a46-58d0-baad-f31fe5893926",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "template_id": "5155fdbd-da90-59a8-b165-d1457d4de604",
    "report_type": "2ü report_type own",
    "title": "2ü title own",
    "generated_at": "2ü generated_at own",
    "generated_by": "aea625b6-578e-512f-9827-1cc90028a45d",
    "format": "pdf",
    "storage_key": "",
    "currency": "",
    "data_snapshot": "{}",
    "metadata": "{}",
    "published_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "published_by": "de688a7c-78f5-592a-a874-4c65c215082f",
    "id": "c4bd96af-c3b1-5002-bc72-e81b4aef99c6",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "template_id": "c8be26b3-78a8-52c4-a313-70ad3429934c",
    "report_type": "3ü report_type own",
    "title": "3ü title own",
    "generated_at": "3ü generated_at own",
    "generated_by": "6fcdd1ca-4b32-51ae-921a-ab8cc79a70d6",
    "format": "3ü format own",
    "storage_key": "3ü storage_key own",
    "currency": "3ü ",
    "data_snapshot": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "published_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "published_by": "59029f3f-a067-5025-8db8-90ab5fb71e1f",
    "id": "4f21a557-377b-5e95-b1ce-1f25bc046af0",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{own}",
    "template_id": "6e90b397-4593-5692-88c4-0f40d69205ee",
    "report_type": "4ü report_type own",
    "title": "4ü title own",
    "generated_at": "4ü generated_at own",
    "generated_by": "3f7e74fe-6d08-567e-8165-d133eb351295",
    "format": "4ü format own",
    "storage_key": "4ü storage_key own",
    "currency": "4ü ",
    "data_snapshot": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "published_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "published_by": "082631c8-a7b0-5e98-920b-99075cabed15",
    "id": "dee07bc3-0a73-5a79-bca0-862d8d7d1d62",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "template_id": "6190cde4-d0fb-5b80-aa4c-8a60c0b54420",
    "report_type": "0ü report_type foreign",
    "title": "0ü title foreign",
    "generated_at": "0ü generated_at foreign",
    "generated_by": "608955ef-877b-5a17-a73e-c3fbc043d8f1",
    "format": "pdf",
    "storage_key": "0ü storage_key foreign",
    "currency": "0ü ",
    "data_snapshot": "{}",
    "metadata": "{}",
    "published_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "published_by": "4ff43b76-d7d1-5afe-8ec4-f507e1cb2d61",
    "id": "038be8bb-a025-5d82-bd6f-6f12b20f4b7e",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "template_id": null,
    "report_type": "1ü report_type foreign",
    "title": "1ü title foreign",
    "generated_at": "1ü generated_at foreign",
    "generated_by": null,
    "format": "pdf",
    "storage_key": null,
    "currency": null,
    "data_snapshot": null,
    "metadata": "{}",
    "published_at": null,
    "published_by": null,
    "id": "7eb98278-5753-5ff9-b32a-1d1a7a17dffc",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "template_id": "ddbff8ec-66dc-5e92-96d3-a9c54ef248fe",
    "report_type": "2ü report_type foreign",
    "title": "2ü title foreign",
    "generated_at": "2ü generated_at foreign",
    "generated_by": "cdbdc1f6-cf91-58ac-966f-81b7404534a1",
    "format": "pdf",
    "storage_key": "",
    "currency": "",
    "data_snapshot": "{}",
    "metadata": "{}",
    "published_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "published_by": "53ccd0b4-737f-5e83-8f60-94851d32160e",
    "id": "76a3102e-28ce-5ae5-b158-ec52da549263",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "template_id": "5e13fcb0-132f-534f-aeff-2505d6b3de60",
    "report_type": "3ü report_type foreign",
    "title": "3ü title foreign",
    "generated_at": "3ü generated_at foreign",
    "generated_by": "ecfefb56-5be0-58b2-9864-e6c06f96ac4a",
    "format": "3ü format foreign",
    "storage_key": "3ü storage_key foreign",
    "currency": "3ü ",
    "data_snapshot": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "published_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "published_by": "49d22a52-485c-59b0-8a3b-8209168f32e4",
    "id": "1b74bbac-c59e-5ce0-b76a-33ba5086c9b7",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "template_id": "5ee2e59f-14dc-57b9-9a0f-232331745d03",
    "report_type": "4ü report_type foreign",
    "title": "4ü title foreign",
    "generated_at": "4ü generated_at foreign",
    "generated_by": "f894f197-b15e-522e-b854-e5f082f34e4a",
    "format": "4ü format foreign",
    "storage_key": "4ü storage_key foreign",
    "currency": "4ü ",
    "data_snapshot": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "published_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "published_by": "7f1c6e01-c8d0-5915-bae8-5adb46bebb1b",
    "id": "419c28a5-4a7f-5467-8d77-b5ce37c585cf",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "template_id": "1f4fb56a-9c9a-5619-814b-7a894988cb99",
    "report_type": "0ü report_type archived",
    "title": "0ü title archived",
    "generated_at": "0ü generated_at archived",
    "generated_by": "9efb84c2-8f9f-5b48-9c2f-f393e5e1bcf4",
    "format": "pdf",
    "storage_key": "0ü storage_key archived",
    "currency": "0ü ",
    "data_snapshot": "{}",
    "metadata": "{}",
    "published_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "published_by": "1ae06f3c-ef36-598e-a649-162d7f048f62",
    "id": "bbd6661e-7e59-5394-a50e-fc6b4a790c37",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "template_id": null,
    "report_type": "1ü report_type archived",
    "title": "1ü title archived",
    "generated_at": "1ü generated_at archived",
    "generated_by": null,
    "format": "pdf",
    "storage_key": null,
    "currency": null,
    "data_snapshot": null,
    "metadata": "{}",
    "published_at": null,
    "published_by": null,
    "id": "b153cdc9-e0d4-5b14-b04f-e0a8696c4c93",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "template_id": "a36ded0e-5237-5606-9c4b-8177f5dfb05a",
    "report_type": "2ü report_type archived",
    "title": "2ü title archived",
    "generated_at": "2ü generated_at archived",
    "generated_by": "e3d27ae6-52e2-5098-8fe8-8df212603bd5",
    "format": "pdf",
    "storage_key": "",
    "currency": "",
    "data_snapshot": "{}",
    "metadata": "{}",
    "published_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "published_by": "d2afea1f-6e56-53a2-af46-2bbeaf88e70c",
    "id": "c30d3387-e1fc-50cd-8280-0fc92ceb4d3b",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "template_id": "bc8f6bec-c059-502e-b91f-5e49ea80dcc3",
    "report_type": "3ü report_type archived",
    "title": "3ü title archived",
    "generated_at": "3ü generated_at archived",
    "generated_by": "334312df-22eb-5a4e-accb-811501c2e175",
    "format": "3ü format archived",
    "storage_key": "3ü storage_key archived",
    "currency": "3ü ",
    "data_snapshot": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "published_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "published_by": "813c16e7-4c2d-5876-b642-40a2a7cefa1e",
    "id": "0c770326-9453-5886-ada2-5e167e6ff6c4",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "template_id": "1e209862-ce6a-517a-a0cb-85e7691caab1",
    "report_type": "4ü report_type archived",
    "title": "4ü title archived",
    "generated_at": "4ü generated_at archived",
    "generated_by": "5e36422f-7371-554e-b222-b718ef6d7c24",
    "format": "4ü format archived",
    "storage_key": "4ü storage_key archived",
    "currency": "4ü ",
    "data_snapshot": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "published_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "published_by": "0252dba8-1cab-572f-8219-fc0805ee9e7d",
    "id": "308d678a-52e3-52c1-952e-67ac74029c14",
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
   "name": "list_kpi_history: all rows",
   "path": "/api/v1/reporting/kpi/history/?project_id={shared}",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_kpi_history: offset = 0",
   "path": "/api/v1/reporting/kpi/history/?project_id={shared}&offset=0",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_kpi_history: offset = 2",
   "path": "/api/v1/reporting/kpi/history/?project_id={shared}&offset=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_kpi_history: offset = 1000",
   "path": "/api/v1/reporting/kpi/history/?project_id={shared}&offset=1000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_kpi_history: bad offset='-1'",
   "path": "/api/v1/reporting/kpi/history/?project_id={shared}&offset=-1",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_kpi_history: bad offset='x'",
   "path": "/api/v1/reporting/kpi/history/?project_id={shared}&offset=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_kpi_history: bad offset='1.5'",
   "path": "/api/v1/reporting/kpi/history/?project_id={shared}&offset=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_kpi_history: bad offset=''",
   "path": "/api/v1/reporting/kpi/history/?project_id={shared}&offset=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_kpi_history: limit = 1",
   "path": "/api/v1/reporting/kpi/history/?project_id={shared}&limit=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_kpi_history: limit = 2",
   "path": "/api/v1/reporting/kpi/history/?project_id={shared}&limit=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_kpi_history: limit = 500",
   "path": "/api/v1/reporting/kpi/history/?project_id={shared}&limit=500",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_kpi_history: bad limit='0'",
   "path": "/api/v1/reporting/kpi/history/?project_id={shared}&limit=0",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_kpi_history: bad limit='501'",
   "path": "/api/v1/reporting/kpi/history/?project_id={shared}&limit=501",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_kpi_history: bad limit='x'",
   "path": "/api/v1/reporting/kpi/history/?project_id={shared}&limit=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_kpi_history: bad limit='1.5'",
   "path": "/api/v1/reporting/kpi/history/?project_id={shared}&limit=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_kpi_history: bad limit=''",
   "path": "/api/v1/reporting/kpi/history/?project_id={shared}&limit=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_kpi_history: second page of one",
   "path": "/api/v1/reporting/kpi/history/?project_id={shared}&limit=1&offset=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_kpi_history: behind the last page",
   "path": "/api/v1/reporting/kpi/history/?project_id={shared}&offset=100000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_kpi_history: an unknown parameter",
   "path": "/api/v1/reporting/kpi/history/?project_id={shared}&no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_reports: all rows",
   "path": "/api/v1/reporting/reports/?project_id={shared}",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_reports: offset = 0",
   "path": "/api/v1/reporting/reports/?project_id={shared}&offset=0",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_reports: offset = 2",
   "path": "/api/v1/reporting/reports/?project_id={shared}&offset=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_reports: offset = 1000",
   "path": "/api/v1/reporting/reports/?project_id={shared}&offset=1000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_reports: bad offset='-1'",
   "path": "/api/v1/reporting/reports/?project_id={shared}&offset=-1",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_reports: bad offset='x'",
   "path": "/api/v1/reporting/reports/?project_id={shared}&offset=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_reports: bad offset='1.5'",
   "path": "/api/v1/reporting/reports/?project_id={shared}&offset=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_reports: bad offset=''",
   "path": "/api/v1/reporting/reports/?project_id={shared}&offset=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_reports: limit = 1",
   "path": "/api/v1/reporting/reports/?project_id={shared}&limit=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_reports: limit = 2",
   "path": "/api/v1/reporting/reports/?project_id={shared}&limit=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_reports: limit = 100",
   "path": "/api/v1/reporting/reports/?project_id={shared}&limit=100",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_reports: bad limit='0'",
   "path": "/api/v1/reporting/reports/?project_id={shared}&limit=0",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_reports: bad limit='101'",
   "path": "/api/v1/reporting/reports/?project_id={shared}&limit=101",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_reports: bad limit='x'",
   "path": "/api/v1/reporting/reports/?project_id={shared}&limit=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_reports: bad limit='1.5'",
   "path": "/api/v1/reporting/reports/?project_id={shared}&limit=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_reports: bad limit=''",
   "path": "/api/v1/reporting/reports/?project_id={shared}&limit=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_reports: second page of one",
   "path": "/api/v1/reporting/reports/?project_id={shared}&limit=1&offset=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_reports: behind the last page",
   "path": "/api/v1/reporting/reports/?project_id={shared}&offset=100000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_reports: an unknown parameter",
   "path": "/api/v1/reporting/reports/?project_id={shared}&no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_report: row 0",
   "path": "/api/v1/reporting/reports/7c53e3e7-1af5-5b17-8278-4360daba3b76",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_report: row 1",
   "path": "/api/v1/reporting/reports/b221496d-ac3a-5888-a311-9638bff85141",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_report: row 2",
   "path": "/api/v1/reporting/reports/8cbb28d7-3ead-58b4-a775-8de2b4775f17",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_report: row 3",
   "path": "/api/v1/reporting/reports/ad9dedfd-80b2-5ca8-a341-14831feb79cd",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_report: row 4",
   "path": "/api/v1/reporting/reports/0bd2ba98-14d0-532b-bd77-690ed5acb80b",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_report: a row of a foreign project",
   "path": "/api/v1/reporting/reports/48c8e1b0-5440-5b36-aea0-5e415bd7ee88",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_report: an unknown id",
   "path": "/api/v1/reporting/reports/c4dc9531-1862-5952-b879-9dfcc80905c8",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_report: no id",
   "path": "/api/v1/reporting/reports/nothing",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "get_report: an unknown parameter",
   "path": "/api/v1/reporting/reports/7c53e3e7-1af5-5b17-8278-4360daba3b76?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  }
 ]
}
""")
