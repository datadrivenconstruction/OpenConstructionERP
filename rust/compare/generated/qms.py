"""Written by rust/port.py."""

from kit import written

ROWS, CASES = written(r"""
{
 "rows": {
  "oe_qms_calibration": [
   {
    "project_id": "{shared}",
    "instrument_id": "0ü instrument_id shared",
    "instrument_name": "0ü instrument_name shared",
    "instrument_type": "0ü instrument_type shared",
    "serial_number": "0ü serial_number shared",
    "manufacturer": "0ü manufacturer shared",
    "calibration_date": {
     "day": "2026-12-01"
    },
    "valid_until": {
     "day": "2026-12-01"
    },
    "calibrated_by": "0ü calibrated_by shared",
    "certificate_url": "0ü certificate_url shared",
    "reference_standard": "0ü reference_standard shared",
    "measurement_uncertainty": "0ü measurement_uncertainty shared",
    "owner_user_id": "6c16ed03-7ec8-5d1a-8061-0c8108d1e215",
    "status": "valid",
    "notes": "0ü notes shared",
    "id": "67bfa700-b1fa-517f-8cf6-1d8cd7cec5ce",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": null,
    "instrument_id": "1ü instrument_id shared",
    "instrument_name": "1ü instrument_name shared",
    "instrument_type": "1ü instrument_type shared",
    "serial_number": null,
    "manufacturer": null,
    "calibration_date": {
     "day": "2026-12-02"
    },
    "valid_until": {
     "day": "2026-12-02"
    },
    "calibrated_by": null,
    "certificate_url": null,
    "reference_standard": null,
    "measurement_uncertainty": null,
    "owner_user_id": null,
    "status": "valid",
    "notes": null,
    "id": "da89619d-b32c-53a5-aa1c-cafa88364ee7",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "instrument_id": "2ü instrument_id shared",
    "instrument_name": "2ü instrument_name shared",
    "instrument_type": "2ü instrument_type shared",
    "serial_number": "",
    "manufacturer": "",
    "calibration_date": {
     "day": "2026-12-03"
    },
    "valid_until": {
     "day": "2026-12-03"
    },
    "calibrated_by": "",
    "certificate_url": "",
    "reference_standard": "",
    "measurement_uncertainty": "",
    "owner_user_id": "f1fd4abf-6f13-52f9-83b0-608a7ddad07e",
    "status": "valid",
    "notes": "",
    "id": "292a7e34-b013-57dd-bdbf-46916a2c1b96",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "instrument_id": "3ü instrument_id shared",
    "instrument_name": "3ü instrument_name shared",
    "instrument_type": "3ü instrument_type shared",
    "serial_number": "3ü serial_number shared",
    "manufacturer": "3ü manufacturer shared",
    "calibration_date": {
     "day": "2026-12-04"
    },
    "valid_until": {
     "day": "2026-12-04"
    },
    "calibrated_by": "3ü calibrated_by shared",
    "certificate_url": "3ü certificate_url shared",
    "reference_standard": "3ü reference_standard shared",
    "measurement_uncertainty": "3ü measurement_uncertainty shared",
    "owner_user_id": "86b5300e-f276-5913-8df0-9aed00d8fe2e",
    "status": "3ü status shared",
    "notes": "3ü notes shared",
    "id": "f6afc1af-afe0-5733-933f-19ae9b9824ff",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "instrument_id": "4ü instrument_id shared",
    "instrument_name": "4ü instrument_name shared",
    "instrument_type": "4ü instrument_type shared",
    "serial_number": "4ü serial_number shared",
    "manufacturer": "4ü manufacturer shared",
    "calibration_date": {
     "day": "2026-12-05"
    },
    "valid_until": {
     "day": "2026-12-05"
    },
    "calibrated_by": "4ü calibrated_by shared",
    "certificate_url": "4ü certificate_url shared",
    "reference_standard": "4ü reference_standard shared",
    "measurement_uncertainty": "4ü measurement_uncertainty shared",
    "owner_user_id": "ff342a31-13df-597b-bc1e-44852f4c0169",
    "status": "4ü status shared",
    "notes": "4ü notes shared",
    "id": "33565ff7-af2c-5d8e-b906-111475b7046a",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_qms_itp_plan": [
   {
    "project_id": "{shared}",
    "name": "0ü name shared",
    "work_type": "0ü work_type shared",
    "wbs_ref": "0ü wbs_ref shared",
    "status": "draft",
    "version": 7,
    "created_by": "0ü created_by shared",
    "id": "3a76477d-f353-569c-b52a-cd04501396d3",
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
    "work_type": "1ü work_type shared",
    "wbs_ref": null,
    "status": "draft",
    "version": 0,
    "created_by": null,
    "id": "ab647bb8-3c80-50b7-b72d-892137d18a43",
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
    "work_type": "2ü work_type shared",
    "wbs_ref": "",
    "status": "draft",
    "version": 0,
    "created_by": "",
    "id": "e4380ac2-65c4-592c-91e1-169a57d42bd3",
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
    "work_type": "3ü work_type shared",
    "wbs_ref": "3ü wbs_ref shared",
    "status": "3ü status shared",
    "version": 2147483647,
    "created_by": "3ü created_by shared",
    "id": "38400848-d1ee-55db-a395-9390120d1994",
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
    "work_type": "4ü work_type shared",
    "wbs_ref": "4ü wbs_ref shared",
    "status": "4ü status shared",
    "version": -3,
    "created_by": "4ü created_by shared",
    "id": "e943ce37-f9d8-525f-ba40-abc2114d68a6",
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
    "work_type": "0ü work_type own",
    "wbs_ref": "0ü wbs_ref own",
    "status": "draft",
    "version": 7,
    "created_by": "0ü created_by own",
    "id": "1bd11cd7-ed6d-51ac-afd9-59dde7b413d5",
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
    "work_type": "1ü work_type own",
    "wbs_ref": null,
    "status": "draft",
    "version": 0,
    "created_by": null,
    "id": "6c57d059-66f1-5082-953d-4bb6f88e3097",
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
    "work_type": "2ü work_type own",
    "wbs_ref": "",
    "status": "draft",
    "version": 0,
    "created_by": "",
    "id": "b1608590-5308-5e74-9401-f66d340f177a",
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
    "work_type": "3ü work_type own",
    "wbs_ref": "3ü wbs_ref own",
    "status": "3ü status own",
    "version": 2147483647,
    "created_by": "3ü created_by own",
    "id": "175971f7-2546-5cf5-b40c-761b38f49f0a",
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
    "work_type": "4ü work_type own",
    "wbs_ref": "4ü wbs_ref own",
    "status": "4ü status own",
    "version": -3,
    "created_by": "4ü created_by own",
    "id": "b585908c-da4b-5142-97e1-424587f038c2",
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
    "work_type": "0ü work_type foreign",
    "wbs_ref": "0ü wbs_ref foreign",
    "status": "draft",
    "version": 7,
    "created_by": "0ü created_by foreign",
    "id": "8acf7331-f9a3-51fa-a5c4-eceda81ebfa8",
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
    "work_type": "1ü work_type foreign",
    "wbs_ref": null,
    "status": "draft",
    "version": 0,
    "created_by": null,
    "id": "66d14321-c400-51b4-adb4-7946969d13f1",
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
    "work_type": "2ü work_type foreign",
    "wbs_ref": "",
    "status": "draft",
    "version": 0,
    "created_by": "",
    "id": "e4be3876-c6b9-53ce-a419-4e326c5ebe76",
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
    "work_type": "3ü work_type foreign",
    "wbs_ref": "3ü wbs_ref foreign",
    "status": "3ü status foreign",
    "version": 2147483647,
    "created_by": "3ü created_by foreign",
    "id": "66994067-494f-5db9-8956-0af355b0d701",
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
    "work_type": "4ü work_type foreign",
    "wbs_ref": "4ü wbs_ref foreign",
    "status": "4ü status foreign",
    "version": -3,
    "created_by": "4ü created_by foreign",
    "id": "ab99085f-a82a-549f-959f-a4c882e6d548",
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
    "work_type": "0ü work_type archived",
    "wbs_ref": "0ü wbs_ref archived",
    "status": "draft",
    "version": 7,
    "created_by": "0ü created_by archived",
    "id": "ec7332eb-cb8a-51f0-b4e4-9bbed941af2f",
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
    "work_type": "1ü work_type archived",
    "wbs_ref": null,
    "status": "draft",
    "version": 0,
    "created_by": null,
    "id": "d053af77-3e0e-522d-96f7-08eaceb49f8e",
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
    "work_type": "2ü work_type archived",
    "wbs_ref": "",
    "status": "draft",
    "version": 0,
    "created_by": "",
    "id": "95adb497-ce61-5643-a97c-3113b43c6adc",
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
    "work_type": "3ü work_type archived",
    "wbs_ref": "3ü wbs_ref archived",
    "status": "3ü status archived",
    "version": 2147483647,
    "created_by": "3ü created_by archived",
    "id": "c0054a54-0468-544a-aa7b-7ab7650c7e09",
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
    "work_type": "4ü work_type archived",
    "wbs_ref": "4ü wbs_ref archived",
    "status": "4ü status archived",
    "version": -3,
    "created_by": "4ü created_by archived",
    "id": "6b38b694-c859-5712-8a80-f7810093f8f0",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_qms_itp_item": [
   {
    "itp_plan_id": "3a76477d-f353-569c-b52a-cd04501396d3",
    "sequence": 7,
    "control_point_name": "0ü control_point_name shared",
    "criteria": "0ü criteria shared",
    "frequency": "0ü frequency shared",
    "method": "0ü method shared",
    "acceptance_criteria": "0ü acceptance_criteria shared",
    "hold_witness_point": "review",
    "responsible_role": "0ü responsible_role shared",
    "signatories_required": 7,
    "boq_position_id": "eb9e3a00-30bd-5efe-afd0-96489f35ab20",
    "csi_section_ref": "0ü csi_section_ref shared",
    "spec_drawing_ref": "0ü spec_drawing_ref shared",
    "bim_element_id": "0ü bim_element_id shared",
    "predecessor_itp_item_id": null,
    "id": "2851f215-0041-5420-b20e-28a2f615af0e",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "itp_plan_id": "ab647bb8-3c80-50b7-b72d-892137d18a43",
    "sequence": 0,
    "control_point_name": "1ü control_point_name shared",
    "criteria": null,
    "frequency": null,
    "method": null,
    "acceptance_criteria": null,
    "hold_witness_point": "review",
    "responsible_role": null,
    "signatories_required": 0,
    "boq_position_id": null,
    "csi_section_ref": null,
    "spec_drawing_ref": null,
    "bim_element_id": null,
    "predecessor_itp_item_id": null,
    "id": "c5470d93-379b-5a3e-80df-c7828f43b4fe",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "itp_plan_id": "e4380ac2-65c4-592c-91e1-169a57d42bd3",
    "sequence": 0,
    "control_point_name": "2ü control_point_name shared",
    "criteria": "",
    "frequency": "",
    "method": "",
    "acceptance_criteria": "",
    "hold_witness_point": "review",
    "responsible_role": "",
    "signatories_required": 0,
    "boq_position_id": "ca006894-b703-5f80-8044-b19b13f2d8fd",
    "csi_section_ref": "",
    "spec_drawing_ref": "",
    "bim_element_id": "",
    "predecessor_itp_item_id": null,
    "id": "96d604d4-3eb6-5533-83f4-83fb4c86e672",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "itp_plan_id": "38400848-d1ee-55db-a395-9390120d1994",
    "sequence": 2147483647,
    "control_point_name": "3ü control_point_name shared",
    "criteria": "3ü criteria shared",
    "frequency": "3ü frequency shared",
    "method": "3ü method shared",
    "acceptance_criteria": "3ü acceptance_criteria shared",
    "hold_witness_point": "3ü hold_witness_",
    "responsible_role": "3ü responsible_role shared",
    "signatories_required": 2147483647,
    "boq_position_id": "5e291442-60c2-5e6f-a662-afcc35b03314",
    "csi_section_ref": "3ü csi_section_ref shared",
    "spec_drawing_ref": "3ü spec_drawing_ref shared",
    "bim_element_id": "3ü bim_element_id shared",
    "predecessor_itp_item_id": null,
    "id": "def28e92-c618-5fb0-a649-2d720556018d",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "itp_plan_id": "e943ce37-f9d8-525f-ba40-abc2114d68a6",
    "sequence": -3,
    "control_point_name": "4ü control_point_name shared",
    "criteria": "4ü criteria shared",
    "frequency": "4ü frequency shared",
    "method": "4ü method shared",
    "acceptance_criteria": "4ü acceptance_criteria shared",
    "hold_witness_point": "4ü hold_witness_",
    "responsible_role": "4ü responsible_role shared",
    "signatories_required": -3,
    "boq_position_id": "cef3cc7b-f73d-5509-a3c1-1407a0d5f71e",
    "csi_section_ref": "4ü csi_section_ref shared",
    "spec_drawing_ref": "4ü spec_drawing_ref shared",
    "bim_element_id": "4ü bim_element_id shared",
    "predecessor_itp_item_id": null,
    "id": "1d3a839e-db77-5e72-9256-4bdff3efcdfe",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_qms_inspection": [
   {
    "itp_item_id": "2851f215-0041-5420-b20e-28a2f615af0e",
    "project_id": "{shared}",
    "location_ref": "0ü location_ref shared",
    "inspector_user_id": "e67e0aeb-368d-56e9-bc9b-51d36ac4ef35",
    "scheduled_at": "0ü scheduled_at shared",
    "performed_at": "0ü performed_at shared",
    "status": "scheduled",
    "bim_element_ref": "0ü bim_element_ref shared",
    "drawing_ref": "0ü drawing_ref shared",
    "notes": "0ü notes shared",
    "photos_json": "[]",
    "attachment_document_ids": "[]",
    "id": "069b3647-bad4-5706-a498-9de496c1f17a",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "itp_item_id": null,
    "project_id": "{shared}",
    "location_ref": null,
    "inspector_user_id": null,
    "scheduled_at": null,
    "performed_at": null,
    "status": "scheduled",
    "bim_element_ref": null,
    "drawing_ref": null,
    "notes": null,
    "photos_json": "[]",
    "attachment_document_ids": "[]",
    "id": "275da4f2-3687-5edf-87ae-ac14780f38d3",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "itp_item_id": "96d604d4-3eb6-5533-83f4-83fb4c86e672",
    "project_id": "{shared}",
    "location_ref": "",
    "inspector_user_id": "46693f79-e27b-5ce4-9fbf-218c2d4cb4f0",
    "scheduled_at": "",
    "performed_at": "",
    "status": "scheduled",
    "bim_element_ref": "",
    "drawing_ref": "",
    "notes": "",
    "photos_json": "[]",
    "attachment_document_ids": "[]",
    "id": "19095ace-c974-56d1-9df8-7d6cb710e635",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "itp_item_id": "def28e92-c618-5fb0-a649-2d720556018d",
    "project_id": "{shared}",
    "location_ref": "3ü location_ref shared",
    "inspector_user_id": "f8c656bc-d053-52a0-9615-053b53a406a3",
    "scheduled_at": "3ü scheduled_at shared",
    "performed_at": "3ü performed_at shared",
    "status": "3ü status shared",
    "bim_element_ref": "3ü bim_element_ref shared",
    "drawing_ref": "3ü drawing_ref shared",
    "notes": "3ü notes shared",
    "photos_json": "[]",
    "attachment_document_ids": "[]",
    "id": "288c1311-1fa5-5dcd-ba9b-0736f2adb470",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "itp_item_id": "1d3a839e-db77-5e72-9256-4bdff3efcdfe",
    "project_id": "{shared}",
    "location_ref": "4ü location_ref shared",
    "inspector_user_id": "97b00863-a486-5b77-9cbd-d786500af118",
    "scheduled_at": "4ü scheduled_at shared",
    "performed_at": "4ü performed_at shared",
    "status": "4ü status shared",
    "bim_element_ref": "4ü bim_element_ref shared",
    "drawing_ref": "4ü drawing_ref shared",
    "notes": "4ü notes shared",
    "photos_json": "[]",
    "attachment_document_ids": "[]",
    "id": "1633b4e4-144a-5606-8b9a-80b713759a0c",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "itp_item_id": "2851f215-0041-5420-b20e-28a2f615af0e",
    "project_id": "{own}",
    "location_ref": "0ü location_ref own",
    "inspector_user_id": "21397529-1d3a-5d00-b5ab-0524fe3be255",
    "scheduled_at": "0ü scheduled_at own",
    "performed_at": "0ü performed_at own",
    "status": "scheduled",
    "bim_element_ref": "0ü bim_element_ref own",
    "drawing_ref": "0ü drawing_ref own",
    "notes": "0ü notes own",
    "photos_json": "[]",
    "attachment_document_ids": "[]",
    "id": "3dcc7d33-ed9f-595d-90bf-5ffd19c212b7",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "itp_item_id": null,
    "project_id": "{own}",
    "location_ref": null,
    "inspector_user_id": null,
    "scheduled_at": null,
    "performed_at": null,
    "status": "scheduled",
    "bim_element_ref": null,
    "drawing_ref": null,
    "notes": null,
    "photos_json": "[]",
    "attachment_document_ids": "[]",
    "id": "78b5c262-1cd1-555f-a0bf-29811a55deb9",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "itp_item_id": "96d604d4-3eb6-5533-83f4-83fb4c86e672",
    "project_id": "{own}",
    "location_ref": "",
    "inspector_user_id": "b9d1ab6e-8ffc-5982-ad0e-dc60ac8d12cd",
    "scheduled_at": "",
    "performed_at": "",
    "status": "scheduled",
    "bim_element_ref": "",
    "drawing_ref": "",
    "notes": "",
    "photos_json": "[]",
    "attachment_document_ids": "[]",
    "id": "d7701650-c703-513c-afdc-1afe9e091515",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "itp_item_id": "def28e92-c618-5fb0-a649-2d720556018d",
    "project_id": "{own}",
    "location_ref": "3ü location_ref own",
    "inspector_user_id": "d917c08e-25fb-568a-9f06-d81789e1fbe3",
    "scheduled_at": "3ü scheduled_at own",
    "performed_at": "3ü performed_at own",
    "status": "3ü status own",
    "bim_element_ref": "3ü bim_element_ref own",
    "drawing_ref": "3ü drawing_ref own",
    "notes": "3ü notes own",
    "photos_json": "[]",
    "attachment_document_ids": "[]",
    "id": "a0b083ee-b01b-5cf7-9b23-b2b1d1a231ea",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "itp_item_id": "1d3a839e-db77-5e72-9256-4bdff3efcdfe",
    "project_id": "{own}",
    "location_ref": "4ü location_ref own",
    "inspector_user_id": "c8b5e350-53cb-5793-a36a-769daa9d108b",
    "scheduled_at": "4ü scheduled_at own",
    "performed_at": "4ü performed_at own",
    "status": "4ü status own",
    "bim_element_ref": "4ü bim_element_ref own",
    "drawing_ref": "4ü drawing_ref own",
    "notes": "4ü notes own",
    "photos_json": "[]",
    "attachment_document_ids": "[]",
    "id": "bf975689-0fa0-5eed-89f2-5b300f6c459d",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "itp_item_id": "2851f215-0041-5420-b20e-28a2f615af0e",
    "project_id": "{foreign}",
    "location_ref": "0ü location_ref foreign",
    "inspector_user_id": "6a950450-69e5-52cb-953b-5faba315f0af",
    "scheduled_at": "0ü scheduled_at foreign",
    "performed_at": "0ü performed_at foreign",
    "status": "scheduled",
    "bim_element_ref": "0ü bim_element_ref foreign",
    "drawing_ref": "0ü drawing_ref foreign",
    "notes": "0ü notes foreign",
    "photos_json": "[]",
    "attachment_document_ids": "[]",
    "id": "97d69ce2-6646-5b76-aad1-34264ed59bba",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "itp_item_id": null,
    "project_id": "{foreign}",
    "location_ref": null,
    "inspector_user_id": null,
    "scheduled_at": null,
    "performed_at": null,
    "status": "scheduled",
    "bim_element_ref": null,
    "drawing_ref": null,
    "notes": null,
    "photos_json": "[]",
    "attachment_document_ids": "[]",
    "id": "4bac92f0-b2b9-506d-a02c-e24674c2e031",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "itp_item_id": "96d604d4-3eb6-5533-83f4-83fb4c86e672",
    "project_id": "{foreign}",
    "location_ref": "",
    "inspector_user_id": "5b2b0afb-88cd-528a-866e-86960d9e601b",
    "scheduled_at": "",
    "performed_at": "",
    "status": "scheduled",
    "bim_element_ref": "",
    "drawing_ref": "",
    "notes": "",
    "photos_json": "[]",
    "attachment_document_ids": "[]",
    "id": "0ddf55f1-0919-5847-8ccf-0c54db43b1e8",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "itp_item_id": "def28e92-c618-5fb0-a649-2d720556018d",
    "project_id": "{foreign}",
    "location_ref": "3ü location_ref foreign",
    "inspector_user_id": "4b31ccc2-a072-5490-993d-986f905d9ec2",
    "scheduled_at": "3ü scheduled_at foreign",
    "performed_at": "3ü performed_at foreign",
    "status": "3ü status foreign",
    "bim_element_ref": "3ü bim_element_ref foreign",
    "drawing_ref": "3ü drawing_ref foreign",
    "notes": "3ü notes foreign",
    "photos_json": "[]",
    "attachment_document_ids": "[]",
    "id": "677e119d-729f-5830-bcda-4cf925b8a1b9",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "itp_item_id": "1d3a839e-db77-5e72-9256-4bdff3efcdfe",
    "project_id": "{foreign}",
    "location_ref": "4ü location_ref foreign",
    "inspector_user_id": "30725a22-f05c-5f12-adb4-b84c17e29a21",
    "scheduled_at": "4ü scheduled_at foreign",
    "performed_at": "4ü performed_at foreign",
    "status": "4ü status foreign",
    "bim_element_ref": "4ü bim_element_ref foreign",
    "drawing_ref": "4ü drawing_ref foreign",
    "notes": "4ü notes foreign",
    "photos_json": "[]",
    "attachment_document_ids": "[]",
    "id": "6de069a4-0e31-5784-b988-8cf1e240da59",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "itp_item_id": "2851f215-0041-5420-b20e-28a2f615af0e",
    "project_id": "{archived}",
    "location_ref": "0ü location_ref archived",
    "inspector_user_id": "36a381e7-4a3b-584b-a412-90318e6a3775",
    "scheduled_at": "0ü scheduled_at archived",
    "performed_at": "0ü performed_at archived",
    "status": "scheduled",
    "bim_element_ref": "0ü bim_element_ref archived",
    "drawing_ref": "0ü drawing_ref archived",
    "notes": "0ü notes archived",
    "photos_json": "[]",
    "attachment_document_ids": "[]",
    "id": "2b1c1e9a-a333-5948-a636-101aecb456ba",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "itp_item_id": null,
    "project_id": "{archived}",
    "location_ref": null,
    "inspector_user_id": null,
    "scheduled_at": null,
    "performed_at": null,
    "status": "scheduled",
    "bim_element_ref": null,
    "drawing_ref": null,
    "notes": null,
    "photos_json": "[]",
    "attachment_document_ids": "[]",
    "id": "766c2ae2-6d8e-525d-8364-e7287538f856",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "itp_item_id": "96d604d4-3eb6-5533-83f4-83fb4c86e672",
    "project_id": "{archived}",
    "location_ref": "",
    "inspector_user_id": "76967e56-a01b-585b-9508-89c8888a9c0c",
    "scheduled_at": "",
    "performed_at": "",
    "status": "scheduled",
    "bim_element_ref": "",
    "drawing_ref": "",
    "notes": "",
    "photos_json": "[]",
    "attachment_document_ids": "[]",
    "id": "bb42c431-cd5c-5d2e-8f33-cf45b7282469",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "itp_item_id": "def28e92-c618-5fb0-a649-2d720556018d",
    "project_id": "{archived}",
    "location_ref": "3ü location_ref archived",
    "inspector_user_id": "729b8ce0-f7d6-56b0-b95f-39ad165a0b87",
    "scheduled_at": "3ü scheduled_at archived",
    "performed_at": "3ü performed_at archived",
    "status": "3ü status archived",
    "bim_element_ref": "3ü bim_element_ref archived",
    "drawing_ref": "3ü drawing_ref archived",
    "notes": "3ü notes archived",
    "photos_json": "[]",
    "attachment_document_ids": "[]",
    "id": "8a5449a9-291d-5a5b-8913-8eeb3f6bc6f2",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "itp_item_id": "1d3a839e-db77-5e72-9256-4bdff3efcdfe",
    "project_id": "{archived}",
    "location_ref": "4ü location_ref archived",
    "inspector_user_id": "5d144ca9-6126-58dc-9f9a-92e056457913",
    "scheduled_at": "4ü scheduled_at archived",
    "performed_at": "4ü performed_at archived",
    "status": "4ü status archived",
    "bim_element_ref": "4ü bim_element_ref archived",
    "drawing_ref": "4ü drawing_ref archived",
    "notes": "4ü notes archived",
    "photos_json": "[]",
    "attachment_document_ids": "[]",
    "id": "6b65b990-56fc-5978-9161-d1aa2b6ea480",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_qms_inspection_attachment": [
   {
    "inspection_id": "069b3647-bad4-5706-a498-9de496c1f17a",
    "document_id": "988447b8-d467-53c7-aca0-09d002d7b5f5",
    "caption": "0ü caption shared",
    "file_hash_sha256": "0ü file_hash_sha256 shared",
    "uploaded_by": "2465cdfe-59d5-504d-b6e9-6e657cf7c516",
    "attached_at": "0ü attached_at shared",
    "id": "4ee77ca4-510b-57ad-a208-f9df60bdedeb",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "inspection_id": "275da4f2-3687-5edf-87ae-ac14780f38d3",
    "document_id": "55a67529-7f3c-5772-b1fa-1bd205d37d51",
    "caption": null,
    "file_hash_sha256": null,
    "uploaded_by": null,
    "attached_at": null,
    "id": "f88071bb-c01d-5b25-99ea-19c73c86e60f",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "inspection_id": "19095ace-c974-56d1-9df8-7d6cb710e635",
    "document_id": "2a8f1c93-b6e1-53ba-83a9-8f861ee1a900",
    "caption": "",
    "file_hash_sha256": "",
    "uploaded_by": "1ae3ffa4-7b14-5043-99dc-c5666132c3b7",
    "attached_at": "",
    "id": "392f7bf6-4902-58ad-a8f2-a022a566585e",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "inspection_id": "288c1311-1fa5-5dcd-ba9b-0736f2adb470",
    "document_id": "dcb15eaa-0f51-5447-b7a6-cfbc6e5b64f3",
    "caption": "3ü caption shared",
    "file_hash_sha256": "3ü file_hash_sha256 shared",
    "uploaded_by": "f764b8f5-010f-5bf4-b3d9-90cd24742340",
    "attached_at": "3ü attached_at shared",
    "id": "696b519f-5924-5fd1-bdeb-d29036d81692",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "inspection_id": "1633b4e4-144a-5606-8b9a-80b713759a0c",
    "document_id": "cb4f7bba-a4ed-5a58-8727-84898576f7d7",
    "caption": "4ü caption shared",
    "file_hash_sha256": "4ü file_hash_sha256 shared",
    "uploaded_by": "601916c3-45a4-5faf-a1e9-d7a119d73781",
    "attached_at": "4ü attached_at shared",
    "id": "4599968d-3383-5a07-a21d-34e734ac0832",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_qms_hold_point_release": [
   {
    "inspection_id": "069b3647-bad4-5706-a498-9de496c1f17a",
    "released_by": "315c3415-89bd-539a-8295-34ff2b4856eb",
    "released_at": "0ü released_at shared",
    "justification": "0ü justification shared",
    "approval_route_id": "ca9e9de7-7995-5e59-ac99-cfbd549aeb06",
    "id": "e362359d-49e6-573c-81b2-3049398d648d",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "inspection_id": "275da4f2-3687-5edf-87ae-ac14780f38d3",
    "released_by": null,
    "released_at": null,
    "justification": null,
    "approval_route_id": null,
    "id": "15843cea-b494-53cf-9003-d2d0c3b19ac1",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "inspection_id": "19095ace-c974-56d1-9df8-7d6cb710e635",
    "released_by": "84c0d2a3-f94c-5c64-acf2-163840ad2a19",
    "released_at": "",
    "justification": "",
    "approval_route_id": "95a42970-f737-5460-b1aa-9ea17c64aa0f",
    "id": "3182e638-e1ed-510d-b297-829b66af146d",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "inspection_id": "288c1311-1fa5-5dcd-ba9b-0736f2adb470",
    "released_by": "68a44b09-a021-5815-8252-372770582e44",
    "released_at": "3ü released_at shared",
    "justification": "3ü justification shared",
    "approval_route_id": "a49a78eb-9c1b-5724-8d6d-9f05d9d9cf76",
    "id": "a6c07f53-5a47-5585-8873-94bf07d36902",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "inspection_id": "1633b4e4-144a-5606-8b9a-80b713759a0c",
    "released_by": "104171b3-d616-5014-9647-ce61aa1a71b1",
    "released_at": "4ü released_at shared",
    "justification": "4ü justification shared",
    "approval_route_id": "26df26ba-dad2-57e1-a2db-a3e1688ac700",
    "id": "5c160e28-99c7-5b2d-963b-23bbe5f7328a",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_qms_itp_template": [
   {
    "csi_division": "0ü csi_division ",
    "work_type": "0ü work_type shared",
    "name": "0ü name shared",
    "description": "0ü description shared",
    "standard_ref": "0ü standard_ref shared",
    "items_json": "[]",
    "is_active": true,
    "version": 7,
    "created_by": "0ü created_by shared",
    "id": "149b925f-fdc1-52fb-8df2-0048ea101284",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "csi_division": "1ü csi_division ",
    "work_type": "1ü work_type shared",
    "name": "1ü name shared",
    "description": null,
    "standard_ref": null,
    "items_json": "[]",
    "is_active": false,
    "version": 0,
    "created_by": null,
    "id": "9149dd09-9cd6-5d40-8b87-536f217600fd",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "csi_division": "2ü csi_division ",
    "work_type": "2ü work_type shared",
    "name": "2ü name shared",
    "description": "",
    "standard_ref": "",
    "items_json": "[]",
    "is_active": true,
    "version": 0,
    "created_by": "",
    "id": "37819127-587c-5e6a-8d5d-815279b916b2",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "csi_division": "3ü csi_division ",
    "work_type": "3ü work_type shared",
    "name": "3ü name shared",
    "description": "3ü description shared",
    "standard_ref": "3ü standard_ref shared",
    "items_json": "[]",
    "is_active": false,
    "version": 2147483647,
    "created_by": "3ü created_by shared",
    "id": "adde4157-3c66-55a5-b079-50069ea99c06",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "csi_division": "4ü csi_division ",
    "work_type": "4ü work_type shared",
    "name": "4ü name shared",
    "description": "4ü description shared",
    "standard_ref": "4ü standard_ref shared",
    "items_json": "[]",
    "is_active": true,
    "version": -3,
    "created_by": "4ü created_by shared",
    "id": "ba2becee-c3a9-50df-8a14-0e9dac8cc651",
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
   "name": "get_calibration: row 0",
   "path": "/api/v1/qms/calibrations/67bfa700-b1fa-517f-8cf6-1d8cd7cec5ce",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_calibration: row 1",
   "path": "/api/v1/qms/calibrations/da89619d-b32c-53a5-aa1c-cafa88364ee7",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_calibration: row 2",
   "path": "/api/v1/qms/calibrations/292a7e34-b013-57dd-bdbf-46916a2c1b96",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_calibration: row 3",
   "path": "/api/v1/qms/calibrations/f6afc1af-afe0-5733-933f-19ae9b9824ff",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_calibration: row 4",
   "path": "/api/v1/qms/calibrations/33565ff7-af2c-5d8e-b906-111475b7046a",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_calibration: a row of a foreign project",
   "path": "/api/v1/qms/calibrations/5b26643a-8ea9-5dd5-8801-98067f866b54",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_calibration: an unknown id",
   "path": "/api/v1/qms/calibrations/c198144d-92b0-5eb9-ae95-ed200823aac8",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_calibration: no id",
   "path": "/api/v1/qms/calibrations/nothing",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "get_calibration: an unknown parameter",
   "path": "/api/v1/qms/calibrations/67bfa700-b1fa-517f-8cf6-1d8cd7cec5ce?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_inspection_evidence: row 0",
   "path": "/api/v1/qms/inspections/4ee77ca4-510b-57ad-a208-f9df60bdedeb/evidence",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_inspection_evidence: row 1",
   "path": "/api/v1/qms/inspections/f88071bb-c01d-5b25-99ea-19c73c86e60f/evidence",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_inspection_evidence: row 2",
   "path": "/api/v1/qms/inspections/392f7bf6-4902-58ad-a8f2-a022a566585e/evidence",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_inspection_evidence: row 3",
   "path": "/api/v1/qms/inspections/696b519f-5924-5fd1-bdeb-d29036d81692/evidence",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_inspection_evidence: row 4",
   "path": "/api/v1/qms/inspections/4599968d-3383-5a07-a21d-34e734ac0832/evidence",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_inspection_evidence: an unknown id",
   "path": "/api/v1/qms/inspections/df954f01-f7f0-5f4c-9f3a-dc90ab445621/evidence",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "list_inspection_evidence: no id",
   "path": "/api/v1/qms/inspections/nothing/evidence",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "list_inspection_evidence: an unknown parameter",
   "path": "/api/v1/qms/inspections/4ee77ca4-510b-57ad-a208-f9df60bdedeb/evidence?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_hold_point_release: row 0",
   "path": "/api/v1/qms/inspections/e362359d-49e6-573c-81b2-3049398d648d/release",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_hold_point_release: row 1",
   "path": "/api/v1/qms/inspections/15843cea-b494-53cf-9003-d2d0c3b19ac1/release",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_hold_point_release: row 2",
   "path": "/api/v1/qms/inspections/3182e638-e1ed-510d-b297-829b66af146d/release",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_hold_point_release: row 3",
   "path": "/api/v1/qms/inspections/a6c07f53-5a47-5585-8873-94bf07d36902/release",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_hold_point_release: row 4",
   "path": "/api/v1/qms/inspections/5c160e28-99c7-5b2d-963b-23bbe5f7328a/release",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_hold_point_release: an unknown id",
   "path": "/api/v1/qms/inspections/499eefef-2ee6-5c52-b77d-952bc6f46fd8/release",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_hold_point_release: no id",
   "path": "/api/v1/qms/inspections/nothing/release",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "get_hold_point_release: an unknown parameter",
   "path": "/api/v1/qms/inspections/e362359d-49e6-573c-81b2-3049398d648d/release?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_itp_plans: all rows",
   "path": "/api/v1/qms/itp-plans?project_id={shared}",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_itp_plans: offset = 0",
   "path": "/api/v1/qms/itp-plans?project_id={shared}&offset=0",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_itp_plans: offset = 2",
   "path": "/api/v1/qms/itp-plans?project_id={shared}&offset=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_itp_plans: offset = 1000",
   "path": "/api/v1/qms/itp-plans?project_id={shared}&offset=1000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_itp_plans: bad offset='-1'",
   "path": "/api/v1/qms/itp-plans?project_id={shared}&offset=-1",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_itp_plans: bad offset='x'",
   "path": "/api/v1/qms/itp-plans?project_id={shared}&offset=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_itp_plans: bad offset='1.5'",
   "path": "/api/v1/qms/itp-plans?project_id={shared}&offset=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_itp_plans: bad offset=''",
   "path": "/api/v1/qms/itp-plans?project_id={shared}&offset=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_itp_plans: limit = 1",
   "path": "/api/v1/qms/itp-plans?project_id={shared}&limit=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_itp_plans: limit = 2",
   "path": "/api/v1/qms/itp-plans?project_id={shared}&limit=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_itp_plans: limit = 200",
   "path": "/api/v1/qms/itp-plans?project_id={shared}&limit=200",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_itp_plans: bad limit='0'",
   "path": "/api/v1/qms/itp-plans?project_id={shared}&limit=0",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_itp_plans: bad limit='201'",
   "path": "/api/v1/qms/itp-plans?project_id={shared}&limit=201",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_itp_plans: bad limit='x'",
   "path": "/api/v1/qms/itp-plans?project_id={shared}&limit=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_itp_plans: bad limit='1.5'",
   "path": "/api/v1/qms/itp-plans?project_id={shared}&limit=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_itp_plans: bad limit=''",
   "path": "/api/v1/qms/itp-plans?project_id={shared}&limit=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_itp_plans: status = draft",
   "path": "/api/v1/qms/itp-plans?project_id={shared}&status=draft",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_itp_plans: status = active",
   "path": "/api/v1/qms/itp-plans?project_id={shared}&status=active",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_itp_plans: status = superseded",
   "path": "/api/v1/qms/itp-plans?project_id={shared}&status=superseded",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_itp_plans: status = closed",
   "path": "/api/v1/qms/itp-plans?project_id={shared}&status=closed",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_itp_plans: bad status='no_such_value'",
   "path": "/api/v1/qms/itp-plans?project_id={shared}&status=no_such_value",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_itp_plans: bad status=''",
   "path": "/api/v1/qms/itp-plans?project_id={shared}&status=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_itp_plans: second page of one",
   "path": "/api/v1/qms/itp-plans?project_id={shared}&limit=1&offset=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_itp_plans: behind the last page",
   "path": "/api/v1/qms/itp-plans?project_id={shared}&offset=100000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_itp_plans: an unknown parameter",
   "path": "/api/v1/qms/itp-plans?project_id={shared}&no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_itp_items: row 0",
   "path": "/api/v1/qms/itp-plans/2851f215-0041-5420-b20e-28a2f615af0e/items",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_itp_items: row 1",
   "path": "/api/v1/qms/itp-plans/c5470d93-379b-5a3e-80df-c7828f43b4fe/items",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_itp_items: row 2",
   "path": "/api/v1/qms/itp-plans/96d604d4-3eb6-5533-83f4-83fb4c86e672/items",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_itp_items: row 3",
   "path": "/api/v1/qms/itp-plans/def28e92-c618-5fb0-a649-2d720556018d/items",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_itp_items: row 4",
   "path": "/api/v1/qms/itp-plans/1d3a839e-db77-5e72-9256-4bdff3efcdfe/items",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_itp_items: an unknown id",
   "path": "/api/v1/qms/itp-plans/e840e767-fee9-5ffc-b576-335c3995a0a2/items",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "list_itp_items: no id",
   "path": "/api/v1/qms/itp-plans/nothing/items",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "list_itp_items: an unknown parameter",
   "path": "/api/v1/qms/itp-plans/2851f215-0041-5420-b20e-28a2f615af0e/items?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_itp_templates: all rows",
   "path": "/api/v1/qms/itp-templates",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_itp_templates: csi_division = '0ü csi_division '",
   "path": "/api/v1/qms/itp-templates?csi_division=0%C3%BC%20csi_division%20",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_itp_templates: csi_division = 'ü'",
   "path": "/api/v1/qms/itp-templates?csi_division=%C3%BC",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_itp_templates: csi_division = 'no such text'",
   "path": "/api/v1/qms/itp-templates?csi_division=no%20such%20text",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_itp_templates: csi_division = '%'",
   "path": "/api/v1/qms/itp-templates?csi_division=%25",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_itp_templates: csi_division = ''",
   "path": "/api/v1/qms/itp-templates?csi_division=",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_itp_templates: bad csi_division='xxxxxxxxxxxxxxxxx'",
   "path": "/api/v1/qms/itp-templates?csi_division=xxxxxxxxxxxxxxxxx",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_itp_templates: work_type = '0ü work_type shared'",
   "path": "/api/v1/qms/itp-templates?work_type=0%C3%BC%20work_type%20shared",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_itp_templates: work_type = 'ü'",
   "path": "/api/v1/qms/itp-templates?work_type=%C3%BC",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_itp_templates: work_type = 'no such text'",
   "path": "/api/v1/qms/itp-templates?work_type=no%20such%20text",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_itp_templates: work_type = '%'",
   "path": "/api/v1/qms/itp-templates?work_type=%25",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_itp_templates: work_type = ''",
   "path": "/api/v1/qms/itp-templates?work_type=",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_itp_templates: bad work_type='xxxxxxxxxxxxxxxxxxxx'",
   "path": "/api/v1/qms/itp-templates?work_type=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_itp_templates: active_only on",
   "path": "/api/v1/qms/itp-templates?active_only=true",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_itp_templates: active_only off",
   "path": "/api/v1/qms/itp-templates?active_only=false",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_itp_templates: bad active_only='nothing'",
   "path": "/api/v1/qms/itp-templates?active_only=nothing",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_itp_templates: bad active_only=''",
   "path": "/api/v1/qms/itp-templates?active_only=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_itp_templates: offset = 0",
   "path": "/api/v1/qms/itp-templates?offset=0",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_itp_templates: offset = 2",
   "path": "/api/v1/qms/itp-templates?offset=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_itp_templates: offset = 1000",
   "path": "/api/v1/qms/itp-templates?offset=1000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_itp_templates: bad offset='-1'",
   "path": "/api/v1/qms/itp-templates?offset=-1",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_itp_templates: bad offset='x'",
   "path": "/api/v1/qms/itp-templates?offset=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_itp_templates: bad offset='1.5'",
   "path": "/api/v1/qms/itp-templates?offset=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_itp_templates: bad offset=''",
   "path": "/api/v1/qms/itp-templates?offset=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_itp_templates: limit = 1",
   "path": "/api/v1/qms/itp-templates?limit=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_itp_templates: limit = 2",
   "path": "/api/v1/qms/itp-templates?limit=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_itp_templates: limit = 500",
   "path": "/api/v1/qms/itp-templates?limit=500",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_itp_templates: bad limit='0'",
   "path": "/api/v1/qms/itp-templates?limit=0",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_itp_templates: bad limit='501'",
   "path": "/api/v1/qms/itp-templates?limit=501",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_itp_templates: bad limit='x'",
   "path": "/api/v1/qms/itp-templates?limit=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_itp_templates: bad limit='1.5'",
   "path": "/api/v1/qms/itp-templates?limit=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_itp_templates: bad limit=''",
   "path": "/api/v1/qms/itp-templates?limit=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_itp_templates: second page of one",
   "path": "/api/v1/qms/itp-templates?limit=1&offset=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_itp_templates: behind the last page",
   "path": "/api/v1/qms/itp-templates?offset=100000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_itp_templates: an unknown parameter",
   "path": "/api/v1/qms/itp-templates?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  }
 ]
}
""")
