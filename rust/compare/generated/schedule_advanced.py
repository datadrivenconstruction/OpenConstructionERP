"""Written by rust/port.py."""

from kit import written

ROWS, CASES = written(r"""
{
 "rows": {
  "oe_schedule_advanced_master_schedule": [
   {
    "project_id": "{shared}",
    "name": "0ü name shared",
    "baseline_date": {
     "day": "2026-12-01"
    },
    "planned_start": {
     "day": "2026-12-01"
    },
    "planned_finish": {
     "day": "2026-12-01"
    },
    "status": "active",
    "notes": "",
    "created_by": "0ü created_by shared",
    "id": "6eca2cb0-1e75-5de2-b5aa-9784ba09797c",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "name": "1ü name shared",
    "baseline_date": null,
    "planned_start": null,
    "planned_finish": null,
    "status": "active",
    "notes": "",
    "created_by": null,
    "id": "3f25f1a9-08e3-5579-beeb-bad377742c7a",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "name": "2ü name shared",
    "baseline_date": {
     "day": "2026-12-03"
    },
    "planned_start": {
     "day": "2026-12-03"
    },
    "planned_finish": {
     "day": "2026-12-03"
    },
    "status": "active",
    "notes": "",
    "created_by": "",
    "id": "bca1bdf6-9c1d-54de-85a9-d9e915c9d784",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "name": "3ü name shared",
    "baseline_date": {
     "day": "2026-12-04"
    },
    "planned_start": {
     "day": "2026-12-04"
    },
    "planned_finish": {
     "day": "2026-12-04"
    },
    "status": "3ü status shared",
    "notes": "3ü notes shared",
    "created_by": "3ü created_by shared",
    "id": "3929553b-d66c-5c3c-a2ec-0cace810a9ca",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "name": "4ü name shared",
    "baseline_date": {
     "day": "2026-12-05"
    },
    "planned_start": {
     "day": "2026-12-05"
    },
    "planned_finish": {
     "day": "2026-12-05"
    },
    "status": "4ü status shared",
    "notes": "4ü notes shared",
    "created_by": "4ü created_by shared",
    "id": "f50f77cd-79bc-5470-8e60-4008600bd381",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "name": "0ü name own",
    "baseline_date": {
     "day": "2026-12-01"
    },
    "planned_start": {
     "day": "2026-12-01"
    },
    "planned_finish": {
     "day": "2026-12-01"
    },
    "status": "active",
    "notes": "",
    "created_by": "0ü created_by own",
    "id": "5c1755c1-c1cd-5136-99eb-1277d4d7efb5",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "name": "1ü name own",
    "baseline_date": null,
    "planned_start": null,
    "planned_finish": null,
    "status": "active",
    "notes": "",
    "created_by": null,
    "id": "b289c707-11bf-53ec-bbc7-46ad10281dfc",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "name": "2ü name own",
    "baseline_date": {
     "day": "2026-12-03"
    },
    "planned_start": {
     "day": "2026-12-03"
    },
    "planned_finish": {
     "day": "2026-12-03"
    },
    "status": "active",
    "notes": "",
    "created_by": "",
    "id": "7967bd37-17c5-53f4-ac85-74e1d236232a",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "name": "3ü name own",
    "baseline_date": {
     "day": "2026-12-04"
    },
    "planned_start": {
     "day": "2026-12-04"
    },
    "planned_finish": {
     "day": "2026-12-04"
    },
    "status": "3ü status own",
    "notes": "3ü notes own",
    "created_by": "3ü created_by own",
    "id": "05e40c0c-d7e6-5b9c-b14b-a9dac517aea0",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{own}",
    "name": "4ü name own",
    "baseline_date": {
     "day": "2026-12-05"
    },
    "planned_start": {
     "day": "2026-12-05"
    },
    "planned_finish": {
     "day": "2026-12-05"
    },
    "status": "4ü status own",
    "notes": "4ü notes own",
    "created_by": "4ü created_by own",
    "id": "92616be1-ba72-56a5-9e64-6807105fb56a",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "name": "0ü name foreign",
    "baseline_date": {
     "day": "2026-12-01"
    },
    "planned_start": {
     "day": "2026-12-01"
    },
    "planned_finish": {
     "day": "2026-12-01"
    },
    "status": "active",
    "notes": "",
    "created_by": "0ü created_by foreign",
    "id": "be0cd8f2-e0a6-55d4-ad9f-03ac4207fd76",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "name": "1ü name foreign",
    "baseline_date": null,
    "planned_start": null,
    "planned_finish": null,
    "status": "active",
    "notes": "",
    "created_by": null,
    "id": "eeb3cf02-e122-5c18-ab97-ee7cabe93eaa",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "name": "2ü name foreign",
    "baseline_date": {
     "day": "2026-12-03"
    },
    "planned_start": {
     "day": "2026-12-03"
    },
    "planned_finish": {
     "day": "2026-12-03"
    },
    "status": "active",
    "notes": "",
    "created_by": "",
    "id": "78a2223b-438e-5961-8ca8-e1fac2d69245",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "name": "3ü name foreign",
    "baseline_date": {
     "day": "2026-12-04"
    },
    "planned_start": {
     "day": "2026-12-04"
    },
    "planned_finish": {
     "day": "2026-12-04"
    },
    "status": "3ü status foreign",
    "notes": "3ü notes foreign",
    "created_by": "3ü created_by foreign",
    "id": "8d533edd-458a-5053-8a63-f8ffa4a79f5c",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "name": "4ü name foreign",
    "baseline_date": {
     "day": "2026-12-05"
    },
    "planned_start": {
     "day": "2026-12-05"
    },
    "planned_finish": {
     "day": "2026-12-05"
    },
    "status": "4ü status foreign",
    "notes": "4ü notes foreign",
    "created_by": "4ü created_by foreign",
    "id": "ad2d8dd2-1f16-56c3-8fa8-c1b7680464b1",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "name": "0ü name archived",
    "baseline_date": {
     "day": "2026-12-01"
    },
    "planned_start": {
     "day": "2026-12-01"
    },
    "planned_finish": {
     "day": "2026-12-01"
    },
    "status": "active",
    "notes": "",
    "created_by": "0ü created_by archived",
    "id": "6b13310d-b126-5ba7-b062-214e93a51875",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "name": "1ü name archived",
    "baseline_date": null,
    "planned_start": null,
    "planned_finish": null,
    "status": "active",
    "notes": "",
    "created_by": null,
    "id": "f77ddbea-dffb-5980-ac2e-93feb7bdb0aa",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "name": "2ü name archived",
    "baseline_date": {
     "day": "2026-12-03"
    },
    "planned_start": {
     "day": "2026-12-03"
    },
    "planned_finish": {
     "day": "2026-12-03"
    },
    "status": "active",
    "notes": "",
    "created_by": "",
    "id": "34707295-e3ca-5167-891d-5ce097b484c3",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "name": "3ü name archived",
    "baseline_date": {
     "day": "2026-12-04"
    },
    "planned_start": {
     "day": "2026-12-04"
    },
    "planned_finish": {
     "day": "2026-12-04"
    },
    "status": "3ü status archived",
    "notes": "3ü notes archived",
    "created_by": "3ü created_by archived",
    "id": "ac529a33-0533-5895-95d5-3b3b2c859a11",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "name": "4ü name archived",
    "baseline_date": {
     "day": "2026-12-05"
    },
    "planned_start": {
     "day": "2026-12-05"
    },
    "planned_finish": {
     "day": "2026-12-05"
    },
    "status": "4ü status archived",
    "notes": "4ü notes archived",
    "created_by": "4ü created_by archived",
    "id": "9651cbb0-547b-550e-b52e-5c12f09aaad4",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_schedule_advanced_phase_plan": [
   {
    "master_schedule_id": "6eca2cb0-1e75-5de2-b5aa-9784ba09797c",
    "name": "0ü name shared",
    "planned_start": {
     "day": "2026-12-01"
    },
    "planned_finish": {
     "day": "2026-12-01"
    },
    "milestone_target_id": "698d2ff9-a15d-5fb8-b6f1-e8756f079e14",
    "pulled_status": "in_planning",
    "pull_session_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "facilitator_id": "{ann}",
    "notes": "",
    "id": "1cd78360-a1c0-53c5-9caf-f2ae8c112c36",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "master_schedule_id": "3f25f1a9-08e3-5579-beeb-bad377742c7a",
    "name": "1ü name shared",
    "planned_start": null,
    "planned_finish": null,
    "milestone_target_id": null,
    "pulled_status": "in_planning",
    "pull_session_at": null,
    "facilitator_id": null,
    "notes": "",
    "id": "14db0f08-053e-57eb-b103-fc53da963506",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "master_schedule_id": "bca1bdf6-9c1d-54de-85a9-d9e915c9d784",
    "name": "2ü name shared",
    "planned_start": {
     "day": "2026-12-03"
    },
    "planned_finish": {
     "day": "2026-12-03"
    },
    "milestone_target_id": "147db620-0978-5d7f-9462-d6a1a30b600e",
    "pulled_status": "in_planning",
    "pull_session_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "facilitator_id": "{ann}",
    "notes": "",
    "id": "8e647f0a-5c9b-5ce4-acdd-09deaa8541fc",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "master_schedule_id": "3929553b-d66c-5c3c-a2ec-0cace810a9ca",
    "name": "3ü name shared",
    "planned_start": {
     "day": "2026-12-04"
    },
    "planned_finish": {
     "day": "2026-12-04"
    },
    "milestone_target_id": "6b32c50f-fe98-52e8-a060-a7abf5550b62",
    "pulled_status": "3ü pulled_status shared",
    "pull_session_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "facilitator_id": "{ben}",
    "notes": "3ü notes shared",
    "id": "e86f9788-1b91-587f-840c-4af9881fc1b2",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "master_schedule_id": "f50f77cd-79bc-5470-8e60-4008600bd381",
    "name": "4ü name shared",
    "planned_start": {
     "day": "2026-12-05"
    },
    "planned_finish": {
     "day": "2026-12-05"
    },
    "milestone_target_id": "114406d7-b0fd-5fa0-bcf6-b8477eb9b9e0",
    "pulled_status": "4ü pulled_status shared",
    "pull_session_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "facilitator_id": "{ann}",
    "notes": "4ü notes shared",
    "id": "7ebd0cb5-dec5-5d60-a34e-b2276fe81115",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_schedule_advanced_look_ahead": [
   {
    "master_schedule_id": "6eca2cb0-1e75-5de2-b5aa-9784ba09797c",
    "period_start": {
     "day": "2026-12-01"
    },
    "period_end": {
     "day": "2026-12-01"
    },
    "window_weeks": 7,
    "generated_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "status": "draft",
    "id": "fd5d61b5-bf14-5676-86d5-bb809c1c2503",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "master_schedule_id": "3f25f1a9-08e3-5579-beeb-bad377742c7a",
    "period_start": {
     "day": "2026-12-02"
    },
    "period_end": {
     "day": "2026-12-02"
    },
    "window_weeks": 0,
    "generated_at": null,
    "status": "draft",
    "id": "668555c2-562c-505b-8e1a-b5a60ac897ab",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "master_schedule_id": "bca1bdf6-9c1d-54de-85a9-d9e915c9d784",
    "period_start": {
     "day": "2026-12-03"
    },
    "period_end": {
     "day": "2026-12-03"
    },
    "window_weeks": 0,
    "generated_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "status": "draft",
    "id": "12f87c66-2d8e-5a00-ad1e-f029ad9900d5",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "master_schedule_id": "3929553b-d66c-5c3c-a2ec-0cace810a9ca",
    "period_start": {
     "day": "2026-12-04"
    },
    "period_end": {
     "day": "2026-12-04"
    },
    "window_weeks": 2147483647,
    "generated_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "status": "3ü status shared",
    "id": "b4bc1e63-f84f-58a5-b7cf-52d9028d2108",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "master_schedule_id": "f50f77cd-79bc-5470-8e60-4008600bd381",
    "period_start": {
     "day": "2026-12-05"
    },
    "period_end": {
     "day": "2026-12-05"
    },
    "window_weeks": -3,
    "generated_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "status": "4ü status shared",
    "id": "a72a9048-20d1-5037-8eec-63f40c9042f4",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_schedule_advanced_constraint": [
   {
    "look_ahead_id": "fd5d61b5-bf14-5676-86d5-bb809c1c2503",
    "task_ref": "8d23438e-b301-5dbd-ba3e-caa9e503a2eb",
    "constraint_type": "0ü constraint_type shared",
    "description": "",
    "owner_user_id": "{ann}",
    "target_clear_date": {
     "day": "2026-12-01"
    },
    "cleared_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "cleared_by": "{ann}",
    "status": "open",
    "linked_type": "0ü linked_type shared",
    "linked_id": "f193ab54-04b4-58e2-ab05-13ce672a2f11",
    "link_resolved_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "id": "0c69d676-f82d-556e-b4be-8700a52f5ba7",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "look_ahead_id": null,
    "task_ref": "39eef7b7-aba9-527b-8087-972dc2e76a76",
    "constraint_type": "1ü constraint_type shared",
    "description": "",
    "owner_user_id": null,
    "target_clear_date": null,
    "cleared_at": null,
    "cleared_by": null,
    "status": "open",
    "linked_type": null,
    "linked_id": null,
    "link_resolved_at": null,
    "id": "e89ce7e8-336a-5283-bdc2-f0fd1857ba67",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "look_ahead_id": "12f87c66-2d8e-5a00-ad1e-f029ad9900d5",
    "task_ref": "e72102ec-d208-5902-8c9f-fd2fa032b947",
    "constraint_type": "2ü constraint_type shared",
    "description": "",
    "owner_user_id": "{ann}",
    "target_clear_date": {
     "day": "2026-12-03"
    },
    "cleared_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "cleared_by": "{ann}",
    "status": "open",
    "linked_type": "",
    "linked_id": "651a7e0a-7b08-514c-a81d-26ef49546aca",
    "link_resolved_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "id": "2f9c3c75-363b-53c8-a554-f8b23d45b1fd",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "look_ahead_id": "b4bc1e63-f84f-58a5-b7cf-52d9028d2108",
    "task_ref": "308be948-502d-5f4d-adb9-566b49e1b5de",
    "constraint_type": "3ü constraint_type shared",
    "description": "3ü description shared",
    "owner_user_id": "{ben}",
    "target_clear_date": {
     "day": "2026-12-04"
    },
    "cleared_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "cleared_by": "{ben}",
    "status": "3ü status shared",
    "linked_type": "3ü linked_type shared",
    "linked_id": "0d06e08e-70be-52d5-8cfb-897a78ac6660",
    "link_resolved_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "id": "90277115-306c-5893-8fee-70635d4822e5",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "look_ahead_id": "a72a9048-20d1-5037-8eec-63f40c9042f4",
    "task_ref": "33b7b997-3ed2-5c06-aafe-905f0868787c",
    "constraint_type": "4ü constraint_type shared",
    "description": "4ü description shared",
    "owner_user_id": "{ann}",
    "target_clear_date": {
     "day": "2026-12-05"
    },
    "cleared_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "cleared_by": "{ann}",
    "status": "4ü status shared",
    "linked_type": "4ü linked_type shared",
    "linked_id": "9c66dd10-5ba5-57cc-ae57-a67d5fb7dfc1",
    "link_resolved_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "id": "ffbe2c76-ef2d-5bc6-b788-9ce2cc05a459",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_schedule_advanced_weekly_plan": [
   {
    "master_schedule_id": "6eca2cb0-1e75-5de2-b5aa-9784ba09797c",
    "week_start_date": {
     "day": "2026-12-01"
    },
    "week_end_date": {
     "day": "2026-12-01"
    },
    "generated_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "facilitator_id": "{ann}",
    "status": "draft",
    "ppc_percent": {
     "decimal": "1.5"
    },
    "notes": "",
    "id": "f3d99327-53a0-5f69-813a-013434ccf0b7",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "master_schedule_id": "3f25f1a9-08e3-5579-beeb-bad377742c7a",
    "week_start_date": {
     "day": "2026-12-02"
    },
    "week_end_date": {
     "day": "2026-12-02"
    },
    "generated_at": null,
    "facilitator_id": null,
    "status": "draft",
    "ppc_percent": null,
    "notes": "",
    "id": "c333291c-3ea8-51c7-99f1-261daa90ef83",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "master_schedule_id": "bca1bdf6-9c1d-54de-85a9-d9e915c9d784",
    "week_start_date": {
     "day": "2026-12-03"
    },
    "week_end_date": {
     "day": "2026-12-03"
    },
    "generated_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "facilitator_id": "{ann}",
    "status": "draft",
    "ppc_percent": {
     "decimal": "0"
    },
    "notes": "",
    "id": "d8a1d22d-d3e5-5306-9d68-12561d95fe72",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "master_schedule_id": "3929553b-d66c-5c3c-a2ec-0cace810a9ca",
    "week_start_date": {
     "day": "2026-12-04"
    },
    "week_end_date": {
     "day": "2026-12-04"
    },
    "generated_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "facilitator_id": "{ben}",
    "status": "3ü status shared",
    "ppc_percent": {
     "decimal": "999"
    },
    "notes": "3ü notes shared",
    "id": "81046e1f-ef83-50d6-be6e-ccf9eb937f0e",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "master_schedule_id": "f50f77cd-79bc-5470-8e60-4008600bd381",
    "week_start_date": {
     "day": "2026-12-05"
    },
    "week_end_date": {
     "day": "2026-12-05"
    },
    "generated_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "facilitator_id": "{ann}",
    "status": "4ü status shared",
    "ppc_percent": {
     "decimal": "-0.01"
    },
    "notes": "4ü notes shared",
    "id": "930a5881-0c4c-5114-97b1-8a10bc5421a9",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_schedule_advanced_commitment": [
   {
    "week_plan_id": "f3d99327-53a0-5f69-813a-013434ccf0b7",
    "task_ref": "8d23438e-b301-5dbd-ba3e-caa9e503a2eb",
    "worker_or_crew": "",
    "promised_qty": {
     "decimal": "1.5"
    },
    "unit": "",
    "planned_start": {
     "day": "2026-12-01"
    },
    "planned_finish": {
     "day": "2026-12-01"
    },
    "status": "planned",
    "made_by_user_id": "{ann}",
    "made_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "completed_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "actual_qty": {
     "decimal": "1.5"
    },
    "subcontractor_id": "32aa04ca-827d-5b58-b49a-dab0ef2a0134",
    "target_progress_pct": {
     "decimal": "1.5"
    },
    "id": "473010cf-c9a4-5e18-a4fc-0ec23c799733",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "week_plan_id": "c333291c-3ea8-51c7-99f1-261daa90ef83",
    "task_ref": "39eef7b7-aba9-527b-8087-972dc2e76a76",
    "worker_or_crew": "",
    "promised_qty": {
     "decimal": "0"
    },
    "unit": "",
    "planned_start": null,
    "planned_finish": null,
    "status": "planned",
    "made_by_user_id": null,
    "made_at": null,
    "completed_at": null,
    "actual_qty": null,
    "subcontractor_id": null,
    "target_progress_pct": null,
    "id": "0286273d-a11c-54a0-883f-54f640bc6d6c",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "week_plan_id": "d8a1d22d-d3e5-5306-9d68-12561d95fe72",
    "task_ref": "e72102ec-d208-5902-8c9f-fd2fa032b947",
    "worker_or_crew": "",
    "promised_qty": {
     "decimal": "0"
    },
    "unit": "",
    "planned_start": {
     "day": "2026-12-03"
    },
    "planned_finish": {
     "day": "2026-12-03"
    },
    "status": "planned",
    "made_by_user_id": "{ann}",
    "made_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "completed_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "actual_qty": {
     "decimal": "0"
    },
    "subcontractor_id": "c7512896-ddba-56f2-948c-170413a5a2b3",
    "target_progress_pct": {
     "decimal": "0"
    },
    "id": "abd877f8-3e11-5401-b60b-326370b67e57",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "week_plan_id": "81046e1f-ef83-50d6-be6e-ccf9eb937f0e",
    "task_ref": "308be948-502d-5f4d-adb9-566b49e1b5de",
    "worker_or_crew": "3ü worker_or_crew shared",
    "promised_qty": {
     "decimal": "999999999999"
    },
    "unit": "3ü unit shared",
    "planned_start": {
     "day": "2026-12-04"
    },
    "planned_finish": {
     "day": "2026-12-04"
    },
    "status": "3ü status shared",
    "made_by_user_id": "{ben}",
    "made_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "completed_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "actual_qty": {
     "decimal": "999999999999"
    },
    "subcontractor_id": "233a0b59-1b08-5208-8f23-38aac7904131",
    "target_progress_pct": {
     "decimal": "999"
    },
    "id": "b5a00ff8-1e65-5d6a-a816-3d8982f1077c",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "week_plan_id": "930a5881-0c4c-5114-97b1-8a10bc5421a9",
    "task_ref": "33b7b997-3ed2-5c06-aafe-905f0868787c",
    "worker_or_crew": "4ü worker_or_crew shared",
    "promised_qty": {
     "decimal": "-0.01"
    },
    "unit": "4ü unit shared",
    "planned_start": {
     "day": "2026-12-05"
    },
    "planned_finish": {
     "day": "2026-12-05"
    },
    "status": "4ü status shared",
    "made_by_user_id": "{ann}",
    "made_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "completed_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "actual_qty": {
     "decimal": "-0.01"
    },
    "subcontractor_id": "63693c2f-ea45-504f-b077-43cf947c56c0",
    "target_progress_pct": {
     "decimal": "-0.01"
    },
    "id": "f85d41a1-263c-547c-8b87-b7179b3dc9d9",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_schedule_advanced_rnc": [
   {
    "commitment_id": "473010cf-c9a4-5e18-a4fc-0ec23c799733",
    "category": "0ü category shared",
    "description": "",
    "recorded_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "recorded_by": "{ann}",
    "root_cause_notes": "",
    "id": "836aedc6-25f3-56e8-85cd-3f8bd166b825",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "commitment_id": "0286273d-a11c-54a0-883f-54f640bc6d6c",
    "category": "1ü category shared",
    "description": "",
    "recorded_at": null,
    "recorded_by": null,
    "root_cause_notes": "",
    "id": "f5c9b94a-031b-5af3-9ffe-a399277e4d50",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "commitment_id": "abd877f8-3e11-5401-b60b-326370b67e57",
    "category": "2ü category shared",
    "description": "",
    "recorded_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "recorded_by": "{ann}",
    "root_cause_notes": "",
    "id": "1edcf6c4-1046-56e3-b84c-dc18ab265ff8",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "commitment_id": "b5a00ff8-1e65-5d6a-a816-3d8982f1077c",
    "category": "3ü category shared",
    "description": "3ü description shared",
    "recorded_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "recorded_by": "{ben}",
    "root_cause_notes": "3ü root_cause_notes shared",
    "id": "2fe4dbb8-c45a-566e-89df-6d8376259ae4",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "commitment_id": "f85d41a1-263c-547c-8b87-b7179b3dc9d9",
    "category": "4ü category shared",
    "description": "4ü description shared",
    "recorded_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "recorded_by": "{ann}",
    "root_cause_notes": "4ü root_cause_notes shared",
    "id": "c0666377-8fb9-5dc1-a0d2-a84fd7364a5b",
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
   "name": "list_master_schedules: all rows",
   "path": "/api/v1/schedule-advanced/master-schedules/?project_id={shared}",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_master_schedules: offset = 0",
   "path": "/api/v1/schedule-advanced/master-schedules/?project_id={shared}&offset=0",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_master_schedules: offset = 2",
   "path": "/api/v1/schedule-advanced/master-schedules/?project_id={shared}&offset=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_master_schedules: offset = 1000",
   "path": "/api/v1/schedule-advanced/master-schedules/?project_id={shared}&offset=1000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_master_schedules: bad offset='-1'",
   "path": "/api/v1/schedule-advanced/master-schedules/?project_id={shared}&offset=-1",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_master_schedules: bad offset='x'",
   "path": "/api/v1/schedule-advanced/master-schedules/?project_id={shared}&offset=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_master_schedules: bad offset='1.5'",
   "path": "/api/v1/schedule-advanced/master-schedules/?project_id={shared}&offset=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_master_schedules: bad offset=''",
   "path": "/api/v1/schedule-advanced/master-schedules/?project_id={shared}&offset=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_master_schedules: limit = 1",
   "path": "/api/v1/schedule-advanced/master-schedules/?project_id={shared}&limit=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_master_schedules: limit = 2",
   "path": "/api/v1/schedule-advanced/master-schedules/?project_id={shared}&limit=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_master_schedules: limit = 200",
   "path": "/api/v1/schedule-advanced/master-schedules/?project_id={shared}&limit=200",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_master_schedules: bad limit='0'",
   "path": "/api/v1/schedule-advanced/master-schedules/?project_id={shared}&limit=0",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_master_schedules: bad limit='201'",
   "path": "/api/v1/schedule-advanced/master-schedules/?project_id={shared}&limit=201",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_master_schedules: bad limit='x'",
   "path": "/api/v1/schedule-advanced/master-schedules/?project_id={shared}&limit=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_master_schedules: bad limit='1.5'",
   "path": "/api/v1/schedule-advanced/master-schedules/?project_id={shared}&limit=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_master_schedules: bad limit=''",
   "path": "/api/v1/schedule-advanced/master-schedules/?project_id={shared}&limit=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_master_schedules: status = 'active'",
   "path": "/api/v1/schedule-advanced/master-schedules/?project_id={shared}&status=active",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_master_schedules: status = 'ü'",
   "path": "/api/v1/schedule-advanced/master-schedules/?project_id={shared}&status=%C3%BC",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_master_schedules: status = 'no such text'",
   "path": "/api/v1/schedule-advanced/master-schedules/?project_id={shared}&status=no%20such%20text",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_master_schedules: status = '%'",
   "path": "/api/v1/schedule-advanced/master-schedules/?project_id={shared}&status=%25",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_master_schedules: status = ''",
   "path": "/api/v1/schedule-advanced/master-schedules/?project_id={shared}&status=",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_master_schedules: second page of one",
   "path": "/api/v1/schedule-advanced/master-schedules/?project_id={shared}&limit=1&offset=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_master_schedules: behind the last page",
   "path": "/api/v1/schedule-advanced/master-schedules/?project_id={shared}&offset=100000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_master_schedules: an unknown parameter",
   "path": "/api/v1/schedule-advanced/master-schedules/?project_id={shared}&no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_master_schedule: row 0",
   "path": "/api/v1/schedule-advanced/master-schedules/6eca2cb0-1e75-5de2-b5aa-9784ba09797c",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_master_schedule: row 1",
   "path": "/api/v1/schedule-advanced/master-schedules/3f25f1a9-08e3-5579-beeb-bad377742c7a",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_master_schedule: row 2",
   "path": "/api/v1/schedule-advanced/master-schedules/bca1bdf6-9c1d-54de-85a9-d9e915c9d784",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_master_schedule: row 3",
   "path": "/api/v1/schedule-advanced/master-schedules/3929553b-d66c-5c3c-a2ec-0cace810a9ca",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_master_schedule: row 4",
   "path": "/api/v1/schedule-advanced/master-schedules/f50f77cd-79bc-5470-8e60-4008600bd381",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_master_schedule: a row of a foreign project",
   "path": "/api/v1/schedule-advanced/master-schedules/5c1755c1-c1cd-5136-99eb-1277d4d7efb5",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_master_schedule: an unknown id",
   "path": "/api/v1/schedule-advanced/master-schedules/e5b84a44-2c1e-5e97-a6d0-880961285b9e",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_master_schedule: no id",
   "path": "/api/v1/schedule-advanced/master-schedules/nothing",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "get_master_schedule: an unknown parameter",
   "path": "/api/v1/schedule-advanced/master-schedules/6eca2cb0-1e75-5de2-b5aa-9784ba09797c?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_phase_plans: all rows",
   "path": "/api/v1/schedule-advanced/phase-plans/?master_schedule_id=6eca2cb0-1e75-5de2-b5aa-9784ba09797c",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_phase_plans: master_schedule_id of a row",
   "path": "/api/v1/schedule-advanced/phase-plans/?master_schedule_id=6eca2cb0-1e75-5de2-b5aa-9784ba09797c",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_phase_plans: master_schedule_id of nothing",
   "path": "/api/v1/schedule-advanced/phase-plans/?master_schedule_id=63ab4b91-1ad7-52ba-9404-6f813f1d9941",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_phase_plans: bad master_schedule_id='nothing'",
   "path": "/api/v1/schedule-advanced/phase-plans/?master_schedule_id=nothing",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_phase_plans: bad master_schedule_id=''",
   "path": "/api/v1/schedule-advanced/phase-plans/?master_schedule_id=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_phase_plans: without master_schedule_id",
   "path": "/api/v1/schedule-advanced/phase-plans/",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_phase_plans: an unknown parameter",
   "path": "/api/v1/schedule-advanced/phase-plans/?master_schedule_id=6eca2cb0-1e75-5de2-b5aa-9784ba09797c&no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_phase_plan: row 0",
   "path": "/api/v1/schedule-advanced/phase-plans/1cd78360-a1c0-53c5-9caf-f2ae8c112c36",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_phase_plan: row 1",
   "path": "/api/v1/schedule-advanced/phase-plans/14db0f08-053e-57eb-b103-fc53da963506",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_phase_plan: row 2",
   "path": "/api/v1/schedule-advanced/phase-plans/8e647f0a-5c9b-5ce4-acdd-09deaa8541fc",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_phase_plan: row 3",
   "path": "/api/v1/schedule-advanced/phase-plans/e86f9788-1b91-587f-840c-4af9881fc1b2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_phase_plan: row 4",
   "path": "/api/v1/schedule-advanced/phase-plans/7ebd0cb5-dec5-5d60-a34e-b2276fe81115",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_phase_plan: an unknown id",
   "path": "/api/v1/schedule-advanced/phase-plans/86007a7f-a4f6-5092-946b-e5d2c733c824",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_phase_plan: no id",
   "path": "/api/v1/schedule-advanced/phase-plans/nothing",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "get_phase_plan: an unknown parameter",
   "path": "/api/v1/schedule-advanced/phase-plans/1cd78360-a1c0-53c5-9caf-f2ae8c112c36?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_look_aheads: all rows",
   "path": "/api/v1/schedule-advanced/look-aheads/?master_schedule_id=6eca2cb0-1e75-5de2-b5aa-9784ba09797c",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_look_aheads: master_schedule_id of a row",
   "path": "/api/v1/schedule-advanced/look-aheads/?master_schedule_id=6eca2cb0-1e75-5de2-b5aa-9784ba09797c",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_look_aheads: master_schedule_id of nothing",
   "path": "/api/v1/schedule-advanced/look-aheads/?master_schedule_id=63ab4b91-1ad7-52ba-9404-6f813f1d9941",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_look_aheads: bad master_schedule_id='nothing'",
   "path": "/api/v1/schedule-advanced/look-aheads/?master_schedule_id=nothing",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_look_aheads: bad master_schedule_id=''",
   "path": "/api/v1/schedule-advanced/look-aheads/?master_schedule_id=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_look_aheads: without master_schedule_id",
   "path": "/api/v1/schedule-advanced/look-aheads/",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_look_aheads: an unknown parameter",
   "path": "/api/v1/schedule-advanced/look-aheads/?master_schedule_id=6eca2cb0-1e75-5de2-b5aa-9784ba09797c&no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_look_ahead: row 0",
   "path": "/api/v1/schedule-advanced/look-aheads/fd5d61b5-bf14-5676-86d5-bb809c1c2503",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_look_ahead: row 1",
   "path": "/api/v1/schedule-advanced/look-aheads/668555c2-562c-505b-8e1a-b5a60ac897ab",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_look_ahead: row 2",
   "path": "/api/v1/schedule-advanced/look-aheads/12f87c66-2d8e-5a00-ad1e-f029ad9900d5",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_look_ahead: row 3",
   "path": "/api/v1/schedule-advanced/look-aheads/b4bc1e63-f84f-58a5-b7cf-52d9028d2108",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_look_ahead: row 4",
   "path": "/api/v1/schedule-advanced/look-aheads/a72a9048-20d1-5037-8eec-63f40c9042f4",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_look_ahead: an unknown id",
   "path": "/api/v1/schedule-advanced/look-aheads/622c3c50-d2dd-58f4-95fe-f09aa8c42519",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_look_ahead: no id",
   "path": "/api/v1/schedule-advanced/look-aheads/nothing",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "get_look_ahead: an unknown parameter",
   "path": "/api/v1/schedule-advanced/look-aheads/fd5d61b5-bf14-5676-86d5-bb809c1c2503?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_constraints: all rows",
   "path": "/api/v1/schedule-advanced/constraints/?look_ahead_id=fd5d61b5-bf14-5676-86d5-bb809c1c2503",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_constraints: look_ahead_id of a row",
   "path": "/api/v1/schedule-advanced/constraints/?look_ahead_id=fd5d61b5-bf14-5676-86d5-bb809c1c2503",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_constraints: look_ahead_id of nothing",
   "path": "/api/v1/schedule-advanced/constraints/?look_ahead_id=63ab4b91-1ad7-52ba-9404-6f813f1d9941",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_constraints: bad look_ahead_id='nothing'",
   "path": "/api/v1/schedule-advanced/constraints/?look_ahead_id=nothing",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_constraints: bad look_ahead_id=''",
   "path": "/api/v1/schedule-advanced/constraints/?look_ahead_id=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_constraints: without look_ahead_id",
   "path": "/api/v1/schedule-advanced/constraints/",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_constraints: an unknown parameter",
   "path": "/api/v1/schedule-advanced/constraints/?look_ahead_id=fd5d61b5-bf14-5676-86d5-bb809c1c2503&no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_constraint: row 0",
   "path": "/api/v1/schedule-advanced/constraints/0c69d676-f82d-556e-b4be-8700a52f5ba7",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_constraint: row 1",
   "path": "/api/v1/schedule-advanced/constraints/e89ce7e8-336a-5283-bdc2-f0fd1857ba67",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_constraint: row 2",
   "path": "/api/v1/schedule-advanced/constraints/2f9c3c75-363b-53c8-a554-f8b23d45b1fd",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_constraint: row 3",
   "path": "/api/v1/schedule-advanced/constraints/90277115-306c-5893-8fee-70635d4822e5",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_constraint: row 4",
   "path": "/api/v1/schedule-advanced/constraints/ffbe2c76-ef2d-5bc6-b788-9ce2cc05a459",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_constraint: an unknown id",
   "path": "/api/v1/schedule-advanced/constraints/37c44fc6-4cfe-5888-bb79-2ff226b7fbd3",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_constraint: no id",
   "path": "/api/v1/schedule-advanced/constraints/nothing",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "get_constraint: an unknown parameter",
   "path": "/api/v1/schedule-advanced/constraints/0c69d676-f82d-556e-b4be-8700a52f5ba7?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_weekly_work_plans: all rows",
   "path": "/api/v1/schedule-advanced/weekly-work-plans/?master_schedule_id=6eca2cb0-1e75-5de2-b5aa-9784ba09797c",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_weekly_work_plans: master_schedule_id of a row",
   "path": "/api/v1/schedule-advanced/weekly-work-plans/?master_schedule_id=6eca2cb0-1e75-5de2-b5aa-9784ba09797c",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_weekly_work_plans: master_schedule_id of nothing",
   "path": "/api/v1/schedule-advanced/weekly-work-plans/?master_schedule_id=63ab4b91-1ad7-52ba-9404-6f813f1d9941",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_weekly_work_plans: bad master_schedule_id='nothing'",
   "path": "/api/v1/schedule-advanced/weekly-work-plans/?master_schedule_id=nothing",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_weekly_work_plans: bad master_schedule_id=''",
   "path": "/api/v1/schedule-advanced/weekly-work-plans/?master_schedule_id=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_weekly_work_plans: without master_schedule_id",
   "path": "/api/v1/schedule-advanced/weekly-work-plans/",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_weekly_work_plans: limit = 1",
   "path": "/api/v1/schedule-advanced/weekly-work-plans/?master_schedule_id=6eca2cb0-1e75-5de2-b5aa-9784ba09797c&limit=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_weekly_work_plans: limit = 2",
   "path": "/api/v1/schedule-advanced/weekly-work-plans/?master_schedule_id=6eca2cb0-1e75-5de2-b5aa-9784ba09797c&limit=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_weekly_work_plans: limit = 520",
   "path": "/api/v1/schedule-advanced/weekly-work-plans/?master_schedule_id=6eca2cb0-1e75-5de2-b5aa-9784ba09797c&limit=520",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_weekly_work_plans: bad limit='0'",
   "path": "/api/v1/schedule-advanced/weekly-work-plans/?master_schedule_id=6eca2cb0-1e75-5de2-b5aa-9784ba09797c&limit=0",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_weekly_work_plans: bad limit='521'",
   "path": "/api/v1/schedule-advanced/weekly-work-plans/?master_schedule_id=6eca2cb0-1e75-5de2-b5aa-9784ba09797c&limit=521",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_weekly_work_plans: bad limit='x'",
   "path": "/api/v1/schedule-advanced/weekly-work-plans/?master_schedule_id=6eca2cb0-1e75-5de2-b5aa-9784ba09797c&limit=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_weekly_work_plans: bad limit='1.5'",
   "path": "/api/v1/schedule-advanced/weekly-work-plans/?master_schedule_id=6eca2cb0-1e75-5de2-b5aa-9784ba09797c&limit=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_weekly_work_plans: bad limit=''",
   "path": "/api/v1/schedule-advanced/weekly-work-plans/?master_schedule_id=6eca2cb0-1e75-5de2-b5aa-9784ba09797c&limit=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_weekly_work_plans: an unknown parameter",
   "path": "/api/v1/schedule-advanced/weekly-work-plans/?master_schedule_id=6eca2cb0-1e75-5de2-b5aa-9784ba09797c&no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_weekly_work_plan: row 0",
   "path": "/api/v1/schedule-advanced/weekly-work-plans/f3d99327-53a0-5f69-813a-013434ccf0b7",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_weekly_work_plan: row 1",
   "path": "/api/v1/schedule-advanced/weekly-work-plans/c333291c-3ea8-51c7-99f1-261daa90ef83",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_weekly_work_plan: row 2",
   "path": "/api/v1/schedule-advanced/weekly-work-plans/d8a1d22d-d3e5-5306-9d68-12561d95fe72",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_weekly_work_plan: row 3",
   "path": "/api/v1/schedule-advanced/weekly-work-plans/81046e1f-ef83-50d6-be6e-ccf9eb937f0e",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_weekly_work_plan: row 4",
   "path": "/api/v1/schedule-advanced/weekly-work-plans/930a5881-0c4c-5114-97b1-8a10bc5421a9",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_weekly_work_plan: an unknown id",
   "path": "/api/v1/schedule-advanced/weekly-work-plans/2d8347f6-0196-56c2-b921-611f9a30ac5f",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_weekly_work_plan: no id",
   "path": "/api/v1/schedule-advanced/weekly-work-plans/nothing",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "get_weekly_work_plan: an unknown parameter",
   "path": "/api/v1/schedule-advanced/weekly-work-plans/f3d99327-53a0-5f69-813a-013434ccf0b7?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_commitments: all rows",
   "path": "/api/v1/schedule-advanced/commitments/?week_plan_id=f3d99327-53a0-5f69-813a-013434ccf0b7",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_commitments: week_plan_id of a row",
   "path": "/api/v1/schedule-advanced/commitments/?week_plan_id=f3d99327-53a0-5f69-813a-013434ccf0b7",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_commitments: week_plan_id of nothing",
   "path": "/api/v1/schedule-advanced/commitments/?week_plan_id=63ab4b91-1ad7-52ba-9404-6f813f1d9941",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_commitments: bad week_plan_id='nothing'",
   "path": "/api/v1/schedule-advanced/commitments/?week_plan_id=nothing",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_commitments: bad week_plan_id=''",
   "path": "/api/v1/schedule-advanced/commitments/?week_plan_id=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_commitments: without week_plan_id",
   "path": "/api/v1/schedule-advanced/commitments/",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_commitments: an unknown parameter",
   "path": "/api/v1/schedule-advanced/commitments/?week_plan_id=f3d99327-53a0-5f69-813a-013434ccf0b7&no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_commitment: row 0",
   "path": "/api/v1/schedule-advanced/commitments/473010cf-c9a4-5e18-a4fc-0ec23c799733",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_commitment: row 1",
   "path": "/api/v1/schedule-advanced/commitments/0286273d-a11c-54a0-883f-54f640bc6d6c",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_commitment: row 2",
   "path": "/api/v1/schedule-advanced/commitments/abd877f8-3e11-5401-b60b-326370b67e57",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_commitment: row 3",
   "path": "/api/v1/schedule-advanced/commitments/b5a00ff8-1e65-5d6a-a816-3d8982f1077c",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_commitment: row 4",
   "path": "/api/v1/schedule-advanced/commitments/f85d41a1-263c-547c-8b87-b7179b3dc9d9",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_commitment: an unknown id",
   "path": "/api/v1/schedule-advanced/commitments/c5840efd-e517-5b1a-a77f-0167fd47c209",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_commitment: no id",
   "path": "/api/v1/schedule-advanced/commitments/nothing",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "get_commitment: an unknown parameter",
   "path": "/api/v1/schedule-advanced/commitments/473010cf-c9a4-5e18-a4fc-0ec23c799733?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_rncs: all rows",
   "path": "/api/v1/schedule-advanced/rncs/?commitment_id=473010cf-c9a4-5e18-a4fc-0ec23c799733",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_rncs: commitment_id of a row",
   "path": "/api/v1/schedule-advanced/rncs/?commitment_id=473010cf-c9a4-5e18-a4fc-0ec23c799733",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_rncs: commitment_id of nothing",
   "path": "/api/v1/schedule-advanced/rncs/?commitment_id=63ab4b91-1ad7-52ba-9404-6f813f1d9941",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_rncs: bad commitment_id='nothing'",
   "path": "/api/v1/schedule-advanced/rncs/?commitment_id=nothing",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_rncs: bad commitment_id=''",
   "path": "/api/v1/schedule-advanced/rncs/?commitment_id=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_rncs: without commitment_id",
   "path": "/api/v1/schedule-advanced/rncs/",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_rncs: an unknown parameter",
   "path": "/api/v1/schedule-advanced/rncs/?commitment_id=473010cf-c9a4-5e18-a4fc-0ec23c799733&no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_rnc: row 0",
   "path": "/api/v1/schedule-advanced/rncs/836aedc6-25f3-56e8-85cd-3f8bd166b825",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_rnc: row 1",
   "path": "/api/v1/schedule-advanced/rncs/f5c9b94a-031b-5af3-9ffe-a399277e4d50",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_rnc: row 2",
   "path": "/api/v1/schedule-advanced/rncs/1edcf6c4-1046-56e3-b84c-dc18ab265ff8",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_rnc: row 3",
   "path": "/api/v1/schedule-advanced/rncs/2fe4dbb8-c45a-566e-89df-6d8376259ae4",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_rnc: row 4",
   "path": "/api/v1/schedule-advanced/rncs/c0666377-8fb9-5dc1-a0d2-a84fd7364a5b",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_rnc: an unknown id",
   "path": "/api/v1/schedule-advanced/rncs/c7caa003-4ed8-5946-9d8a-b814f7402438",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_rnc: no id",
   "path": "/api/v1/schedule-advanced/rncs/nothing",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "get_rnc: an unknown parameter",
   "path": "/api/v1/schedule-advanced/rncs/836aedc6-25f3-56e8-85cd-3f8bd166b825?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  }
 ]
}
""")
