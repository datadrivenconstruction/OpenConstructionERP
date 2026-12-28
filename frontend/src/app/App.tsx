// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { landingPath } from '@/shared/lib/workPrefs';
import { Suspense, lazy, useState, useCallback, useEffect, useLayoutEffect, useContext, createContext } from 'react';
import { Routes, Route, Navigate, Outlet, useLocation, useMatch, useParams } from 'react-router-dom';
import { AdvisorRedirect } from '@/features/erp-chat/AdvisorRedirect';
import { AppLayout } from './layout';
import { DashboardPage } from '@/features/dashboard';
import { LoginPage, RegisterPage, ForgotPasswordPage, ResetPasswordPage, VerifyEmailPage, AuthedHome } from '@/features/auth';
import { ProjectsPage, CreateProjectPage, ProjectDetailPage, ProjectSettingsPage } from '@/features/projects';
// Import the lightweight BOQ pages from their source modules directly,
// NOT via the `@/features/boq` barrel.  The barrel re-exports
// `BOQEditorPage`, which statically pulls `BOQGrid` → `ag-grid-react` +
// `ag-grid-community` (~900 KB).  An eager barrel import evaluates the
// whole barrel graph, so ag-grid landed in the initial `index` chunk and
// defeated the `lazy(() => import('@/features/boq/BOQEditorPage'))` below
// (V320-PERF-01).  Deep-importing the light pages severs that eager edge
// so ag-grid stays in the lazy BOQ-editor chunk.
import { BOQListPage } from '@/features/boq/BOQListPage';
import { CreateBOQPage } from '@/features/boq/CreateBOQPage';
import { TemplatesPage } from '@/features/boq/TemplatesPage';
import { TemplateEditorPage } from '@/features/boq/TemplateEditorPage';
import { syncCustomUnitsFromServer } from '@/features/boq/boqHelpers';
// Pure URL helpers, no React or grid code: safe on the eager edge.
import { rulesTabFromParams } from '@/features/bim/quantityRuleLinks';
import { NlRuleBuilderPanel } from '@/features/compliance';
import { useModuleRouteElements } from '@/modules/ModuleRoutes';
import { heavyLazy } from '@/shared/ui/DemoHeavyGate';
import { DatabaseSetupPage } from '@/features/setup';
import { ModuleVideosSlot } from '@/features/videos/ModuleVideosSlot';
import { BrandLockup, SkeletonTable, ShortcutsDialog, CommandPalette, ToastContainer, GlobalTitleTooltip, DemoReadOnlyDialog, BackgroundInstallBanner, ErrorBoundary, NotFoundPage, ProductTour, OfflineBanner, DesktopPortBanner, PWAInstallPrompt } from '@/shared/ui';
import { TableEnhancerHost } from '@/shared/ui/TableEnhancerHost';
import { ChecksPanel } from '@/shared/ui/ChecksPanel';
import { AdminOnly } from '@/shared/auth/AdminOnly';
import GlobalSearchModal from '@/features/search/GlobalSearchModal';
import { useGlobalSearchStore } from '@/stores/useGlobalSearchStore';
import { FloatingQueuePanel } from './layout/FloatingQueuePanel';
import { useAuthStore } from '@/stores/useAuthStore';
import { useThemeStore } from '@/stores/useThemeStore';
import { useAppearanceStore } from '@/stores/useAppearanceStore';
import { applyAppearance } from '@/shared/lib/appearance';
import { applyComfort, readComfort } from '@/shared/lib/comfort';
import { applyMenu } from '@/shared/lib/menuAppearance';
import { useBrandingStore } from '@/stores/useBrandingStore';
import { usePreferencesStore } from '@/stores/usePreferencesStore';
import { useModuleStore } from '@/stores/useModuleStore';
import { hydrateInfoBlocksFromServer } from '@/stores/useInfoBlockPrefsStore';
import { useViewModeDefault } from './layout/useViewModeDefault';
import { ddcVerifyIntegrity, ddcInjectMeta, DDC_ORIGIN } from '@/shared/lib/ddc-integrity';
import { NavigationProgress } from '@/shared/lib/navigationProgress';
import { useKeyboardShortcuts } from '@/shared/hooks/useKeyboardShortcuts';
import { useTranslation } from 'react-i18next';
import { ProjectRouteGate } from './ProjectRouteGate';
import { getLanguageByCode } from './i18n';
import { initErrorLogger } from '@/shared/lib/errorLogger';
import { installDesktopExternalLinks } from '@/shared/lib/desktop';

// Lazy-loaded heavy pages — code-split into separate chunks
const BOQEditorPage = lazy(() =>
  import('@/features/boq/BOQEditorPage').then((m) => ({ default: m.BOQEditorPage }))
);
const CostModelPage = lazy(() =>
  import('@/features/costmodel/CostModelPage').then((m) => ({ default: m.CostModelPage }))
);
const CostControlPage = lazy(() =>
  import('@/features/cost-control/CostControlPage').then((m) => ({ default: m.CostControlPage }))
);
const SchedulePage = lazy(() =>
  import('@/features/schedule/SchedulePage').then((m) => ({ default: m.SchedulePage }))
);
const TakeoffPage = lazy(() =>
  import('@/features/takeoff/TakeoffPage').then((m) => ({ default: m.TakeoffPage }))
);
const CadDataExplorerPage = lazy(() =>
  import('@/features/cad-explorer/CadDataExplorerPage').then((m) => ({ default: m.CadDataExplorerPage }))
);
const PointCloudPage = heavyLazy(() =>
  import('@/features/pointcloud/PointCloudPage').then((m) => ({ default: m.PointCloudPage }))
);
const PipelinesPage = lazy(() =>
  import('@/features/pipelines/PipelinesPage').then((m) => ({ default: m.PipelinesPage }))
);
const MatchElementsPage = lazy(() =>
  import('@/features/match-elements/MatchElementsPage').then((m) => ({ default: m.MatchElementsPage }))
);
const NotificationsPage = lazy(() =>
  import('@/features/notifications/NotificationsPage').then((m) => ({ default: m.NotificationsPage }))
);
const QualityConceptPage = lazy(() =>
  import('@/features/quality_concept').then((m) => ({ default: m.QualityConceptPage }))
);
const HseFramePage = lazy(() =>
  import('@/features/hse_frame').then((m) => ({ default: m.HseFramePage }))
);
const FundingPage = lazy(() =>
  import('@/features/funding/FundingPage').then((m) => ({ default: m.FundingPage }))
);
const CommitmentReleasePage = lazy(() =>
  import('@/features/commitment_release').then((m) => ({ default: m.CommitmentReleasePage }))
);
const EconomicsPage = lazy(() =>
  import('@/features/economics').then((m) => ({ default: m.EconomicsPage }))
);
const DeliveryModelPage = lazy(() =>
  import('@/features/delivery_model/DeliveryModelPage').then((m) => ({ default: m.DeliveryModelPage }))
);
const PlantRegisterPage = lazy(() =>
  import('@/features/plant_register').then((m) => ({ default: m.PlantRegisterPage }))
);
const ProcurementConceptPage = lazy(() =>
  import('@/features/procurement_concept/ProcurementConceptPage').then((m) => ({ default: m.ProcurementConceptPage }))
);
const StakeholdersPage = lazy(() =>
  import('@/features/stakeholders/StakeholdersPage').then((m) => ({ default: m.StakeholdersPage }))
);
const ProjectGovernancePage = lazy(() =>
  import('@/features/project_governance/ProjectGovernancePage').then((m) => ({ default: m.ProjectGovernancePage }))
);
const TenderingPage = lazy(() =>
  import('@/features/tendering/TenderingPage').then((m) => ({ default: m.TenderingPage }))
);
const PermitsPage = lazy(() =>
  import('@/features/permits/PermitsPage').then((m) => ({ default: m.PermitsPage }))
);
const ReportsPage = lazy(() =>
  import('@/features/reports/ReportsPage').then((m) => ({ default: m.ReportsPage }))
);
const CatalogPage = lazy(() =>
  import('@/features/catalog/CatalogPage').then((m) => ({ default: m.CatalogPage }))
);
const ProjectCataloguePage = lazy(() =>
  import('@/features/project-catalogue').then((m) => ({ default: m.ProjectCataloguePage }))
);
const ERPChatPage = lazy(() =>
  import('@/features/erp-chat/full-page/ChatFullPage')
);
const AgentProposalsPage = lazy(() =>
  import('@/features/agent-proposals/AgentProposalsPage')
);
const ERPChatAdminStatsPage = lazy(() =>
  import('@/features/erp-chat/AdminStatsPage')
);
const ChangeOrdersPage = lazy(() =>
  import('@/features/changeorders/ChangeOrdersPage').then((m) => ({ default: m.ChangeOrdersPage }))
);
const AnalyticsPage = lazy(() =>
  import('@/features/analytics/AnalyticsPage').then((m) => ({ default: m.AnalyticsPage }))
);
const RiskRegisterPage = lazy(() =>
  import('@/features/risk/RiskRegisterPage').then((m) => ({ default: m.RiskRegisterPage }))
);
// DocumentsPage merged into the unified File Manager — /documents now
// redirects to /files. Keeping the source file on disk for cleanup in a
// later release; nothing imports DocumentsPage today.
const PhotosPage = lazy(() => import('@/features/photos/PhotosPage').then((m) => ({ default: m.PhotosPage })));
const PhotoComparePage = lazy(() =>
  import('@/features/photos/ComparePage').then((m) => ({ default: m.PhotoComparePage }))
);
const SiteWalkPage = lazy(() => import('@/features/photos/SiteWalkPage').then((m) => ({ default: m.SiteWalkPage })));
// RequirementsPage merged into /bim/rules — route removed, redirect added
// const RequirementsPage = lazy(() =>
//   import('@/features/requirements/RequirementsPage').then((m) => ({ default: m.RequirementsPage }))
// );
// Wave 4 / T13 — ISO 19650 EIR (Employer Information Requirements) matrix.
const RequirementsMatrixPage = lazy(() =>
  import('@/features/requirements/RequirementsMatrixPage').then((m) => ({
    default: m.RequirementsMatrixPage,
  })),
);
const MarkupsPage = lazy(() =>
  import('@/features/markups/MarkupsPage').then((m) => ({ default: m.MarkupsPage }))
);
const PdfComparePage = lazy(() =>
  import('@/features/markups/PdfCompare').then((m) => ({ default: m.PdfComparePage }))
);
const PunchListPage = lazy(() =>
  import('@/features/punchlist/PunchListPage').then((m) => ({ default: m.PunchListPage }))
);
const IssuesHubPage = lazy(() =>
  import('@/features/issues/IssuesHubPage').then((m) => ({ default: m.IssuesHubPage }))
);
const DeadlinesPage = lazy(() =>
  import('@/features/deadlines/DeadlinesPage').then((m) => ({ default: m.DeadlinesPage }))
);
const BcfPage = lazy(() => import('@/features/bcf/BcfPage').then((m) => ({ default: m.BcfPage })));
const ModelReviewPage = heavyLazy(() =>
  import('@/features/bim/ModelReviewPage').then((m) => ({ default: m.ModelReviewPage }))
);
const DrawingComparePage = lazy(() =>
  import('@/features/drawing-compare/DrawingComparePage').then((m) => ({ default: m.DrawingComparePage }))
);
const PlanRoomPage = lazy(() =>
  import('@/features/plan-room/PlanRoomPage').then((m) => ({ default: m.PlanRoomPage }))
);
const ProgressPage = lazy(() =>
  import('@/features/progress/ProgressPage').then((m) => ({ default: m.ProgressPage }))
);
const LocationsPage = lazy(() =>
  import('@/features/locations/LocationsPage').then((m) => ({ default: m.LocationsPage }))
);
const CloseoutPage = lazy(() => import('@/features/closeout/CloseoutPage'));
const InboxPage = lazy(() =>
  import('@/features/inbox').then((m) => ({ default: m.InboxPage })),
);
const FieldReportsPage = lazy(() =>
  import('@/features/fieldreports/FieldReportsPage').then((m) => ({ default: m.FieldReportsPage }))
);
const FieldTimePage = lazy(() =>
  import('@/features/field-time').then((m) => ({ default: m.FieldTimePage }))
);
const SiteSensorsPage = lazy(() =>
  import('@/features/site_sensors').then((m) => ({ default: m.SiteSensorsPage }))
);
const FinancePage = lazy(() =>
  import('@/features/finance/FinancePage').then((m) => ({ default: m.FinancePage }))
);
const ProcurementPage = lazy(() =>
  import('@/features/procurement/ProcurementPage').then((m) => ({ default: m.ProcurementPage }))
);
const SafetyPage = lazy(() =>
  import('@/features/safety/SafetyPage').then((m) => ({ default: m.SafetyPage }))
);
const CredentialsPage = lazy(() =>
  import('@/features/credentials/CredentialsPage').then((m) => ({ default: m.CredentialsPage }))
);
const ProjectStaffingPage = lazy(() =>
  import('@/features/staffing/ProjectStaffingPage').then((m) => ({ default: m.ProjectStaffingPage }))
);
const RequirementSpecPage = lazy(() =>
  import('@/features/requirement_spec/RequirementSpecPage').then((m) => ({ default: m.RequirementSpecPage }))
);
const EngineeringBriefPage = lazy(() =>
  import('@/features/engineering_brief/EngineeringBriefPage').then((m) => ({ default: m.EngineeringBriefPage }))
);
const ProjectHandbookPage = lazy(() =>
  import('@/features/project_handbook/ProjectHandbookPage').then((m) => ({ default: m.ProjectHandbookPage }))
);
const ModuleBuilderPage = lazy(() =>
  import('@/features/module-builder/ModuleBuilderPage').then((m) => ({ default: m.ModuleBuilderPage }))
);
// One screen for every module ever built on this instance: it renders from the
// specification the module serves, because a runtime module cannot ship a
// compiled screen of its own.
const RuntimeModulePage = lazy(() =>
  import('@/features/modules/RuntimeModulePage').then((m) => ({ default: m.RuntimeModulePage })),
);
const GeneratedModulePage = lazy(() =>
  import('@/features/module-builder/GeneratedModulePage').then((m) => ({
    default: m.GeneratedModulePage,
  }))
);
const ContactsPage = lazy(() =>
  import('@/features/contacts/ContactsPage').then((m) => ({ default: m.ContactsPage }))
);
const TasksPage = lazy(() =>
  import('@/features/tasks/TasksPage').then((m) => ({ default: m.TasksPage }))
);
const RFIPage = lazy(() =>
  import('@/features/rfi/RFIPage').then((m) => ({ default: m.RFIPage }))
);
const RFIDetailPage = lazy(() =>
  import('@/features/rfi/RFIDetailPage').then((m) => ({ default: m.RFIDetailPage }))
);
const SubmittalsPage = lazy(() =>
  import('@/features/submittals/SubmittalsPage').then((m) => ({ default: m.SubmittalsPage }))
);
const CorrespondencePage = lazy(() =>
  import('@/features/correspondence/CorrespondencePage').then((m) => ({ default: m.CorrespondencePage }))
);
// International delivery / authority modules (frontends added this wave).
const AuthoritySubmissionPage = lazy(() =>
  import('@/features/authority-submission/AuthoritySubmissionPage').then((m) => ({ default: m.AuthoritySubmissionPage }))
);
const ReviewAuthorityPage = lazy(() =>
  import('@/features/review-authority/ReviewAuthorityPage').then((m) => ({ default: m.ReviewAuthorityPage }))
);
const SigningPage = lazy(() =>
  import('@/features/signing/SigningPage').then((m) => ({ default: m.SigningPage }))
);
const SourceDataPage = lazy(() =>
  import('@/features/source-data/SourceDataPage').then((m) => ({ default: m.SourceDataPage }))
);
const ProjectRoutePage = lazy(() =>
  import('@/features/project-route/ProjectRoutePage').then((m) => ({ default: m.ProjectRoutePage }))
);
const SiteNoticesPage = lazy(() =>
  import('@/features/site-notices/SiteNoticesPage').then((m) => ({ default: m.SiteNoticesPage }))
);
const SiteSupervisionPage = lazy(() =>
  import('@/features/site-supervision/SiteSupervisionPage').then((m) => ({ default: m.SiteSupervisionPage }))
);
const CDEPage = lazy(() =>
  import('@/features/cde/CDEPage').then((m) => ({ default: m.CDEPage }))
);
const TransmittalsPage = lazy(() =>
  import('@/features/transmittals/TransmittalsPage').then((m) => ({ default: m.TransmittalsPage }))
);
const MeetingsPage = lazy(() =>
  import('@/features/meetings/MeetingsPage').then((m) => ({ default: m.MeetingsPage }))
);
const InspectionsPage = lazy(() =>
  import('@/features/inspections/InspectionsPage').then((m) => ({ default: m.InspectionsPage }))
);
const NCRPage = lazy(() =>
  import('@/features/ncr/NCRPage').then((m) => ({ default: m.NCRPage }))
);
// Post-calculation (backend module oe_postcalc): the estimate reconciled
// against what the site actually booked and consumed.
const PostCalcPage = lazy(() =>
  import('@/features/postcalc/PostCalcPage').then((m) => ({ default: m.PostCalcPage }))
);
// Delivery-lifecycle registers (backend modules oe_site_inventory / oe_site_prep /
// oe_temporary_works / oe_interface_management / oe_defects_liability).
const SiteInventoryPage = lazy(() =>
  import('@/features/site-inventory/SiteInventoryPage').then((m) => ({ default: m.SiteInventoryPage }))
);
const SitePrepPage = lazy(() =>
  import('@/features/site-prep/SitePrepPage').then((m) => ({ default: m.SitePrepPage }))
);
const TemporaryWorksPage = lazy(() =>
  import('@/features/temporary-works/TemporaryWorksPage').then((m) => ({ default: m.TemporaryWorksPage }))
);
const InterfaceManagementPage = lazy(() =>
  import('@/features/interface-management/InterfaceManagementPage').then((m) => ({
    default: m.InterfaceManagementPage,
  }))
);
const ConditionPage = lazy(() =>
  import('@/features/condition').then((m) => ({ default: m.ConditionPage }))
);
const LeasingPage = lazy(() =>
  import('@/features/leasing').then((m) => ({ default: m.LeasingPage }))
);
const LeaseDetailPage = lazy(() =>
  import('@/features/leasing').then((m) => ({ default: m.LeaseDetailPage }))
);
const DefectsLiabilityPage = lazy(() =>
  import('@/features/defects-liability/DefectsLiabilityPage').then((m) => ({
    default: m.DefectsLiabilityPage,
  }))
);
const BidDayPage = lazy(() =>
  import('@/features/bid-day/BidDayPage').then((m) => ({
    default: m.BidDayPage,
  }))
);
const BidNoBidPage = lazy(() =>
  import('@/features/bid-no-bid/BidNoBidPage').then((m) => ({
    default: m.BidNoBidPage,
  }))
);
const OwnerSchedulePage = lazy(() =>
  import('@/features/owner-schedule/OwnerSchedulePage').then((m) => ({
    default: m.OwnerSchedulePage,
  }))
);
const OfferPage = lazy(() =>
  import('@/features/offers/OfferPage').then((m) => ({
    default: m.OfferPage,
  }))
);
const QuoteCapturePage = lazy(() =>
  import('@/features/quote-capture/QuoteCapturePage').then((m) => ({
    default: m.QuoteCapturePage,
  }))
);
const GuaranteesPage = lazy(() =>
  import('@/features/guarantees/GuaranteesPage').then((m) => ({
    default: m.GuaranteesPage,
  }))
);
const GuaranteeDetailPage = lazy(() =>
  import('@/features/guarantees/GuaranteeDetailPage').then((m) => ({
    default: m.GuaranteeDetailPage,
  }))
);
const GuaranteesExposurePage = lazy(() =>
  import('@/features/guarantees/GuaranteesExposurePage').then((m) => ({
    default: m.GuaranteesExposurePage,
  }))
);
const WipReportPage = lazy(() =>
  import('@/features/wip_report/WipReportPage').then((m) => ({ default: m.WipReportPage }))
);
const ProjectWipPage = lazy(() =>
  import('@/features/wip_report/ProjectWipPage').then((m) => ({ default: m.ProjectWipPage }))
);
const AccountingSyncPage = lazy(() =>
  import('@/features/accounting-sync/AccountingSyncPage').then((m) => ({
    default: m.AccountingSyncPage,
  }))
);
const AccountingSyncOAuthCallbackPage = lazy(() =>
  import('@/features/accounting-sync/OAuthCallbackPage').then((m) => ({
    default: m.OAuthCallbackPage,
  }))
);
const MoCPage = lazy(() =>
  import('@/features/moc/MoCPage').then((m) => ({ default: m.MoCPage }))
);
const ConstructionControlPage = lazy(() =>
  import('@/features/construction_control').then((m) => ({ default: m.ConstructionControlPage }))
);
const PortfolioPage = lazy(() =>
  import('@/features/portfolio').then((m) => ({ default: m.PortfolioPage }))
);
const CapitalPlanPage = lazy(() =>
  import('@/features/capital_plan').then((m) => ({ default: m.CapitalPlanPage }))
);
const ReportingPage = lazy(() =>
  import('@/features/reporting/ReportingPage').then((m) => ({ default: m.ReportingPage }))
);
const DwgTakeoffPage = lazy(() =>
  import('@/features/dwg-takeoff/DwgTakeoffPage').then((m) => ({ default: m.DwgTakeoffPage }))
);
const AssetsPage = lazy(() =>
  import('@/features/bim/AssetsPage').then((m) => ({ default: m.AssetsPage }))
);
const BIMPage = heavyLazy(() =>
  import('@/features/bim/BIMPage').then((m) => ({ default: m.BIMPage }))
);
const BIMQuantityRulesPage = lazy(() =>
  import('@/features/bim/BIMQuantityRulesPage').then((m) => ({ default: m.BIMQuantityRulesPage }))
);
const ClashDetectionPage = lazy(() =>
  import('@/features/clash/ClashDetectionPage').then((m) => ({ default: m.ClashDetectionPage }))
);
const ClashProfileManager = lazy(() => import('@/features/clash/ClashProfileManager'));
const UserManagementPage = lazy(() =>
  import('@/features/users/UserManagementPage').then((m) => ({ default: m.UserManagementPage }))
);
// Project-scoped activity timeline — cross-module feed of every change.
const TimelinePage = lazy(() =>
  import('@/features/timeline').then((m) => ({ default: m.TimelinePage }))
);
// Admin only: read-only audit-log timeline.
const AuditLogPage = lazy(() =>
  import('@/features/admin/AuditLogPage').then((m) => ({ default: m.AuditLogPage }))
);
// (PermissionsMatrixPage now mounts inside GovernancePage — see below.)
// Admin: Epic B / B11 — outbound notification webhook targets.
const WebhookTargetsPage = lazy(() =>
  import('@/features/admin/WebhookTargetsPage').then((m) => ({
    default: m.WebhookTargetsPage,
  })),
);
// (ApprovalRoutesPage now mounts inside GovernancePage — see below.)
// Governance — one module merging Permissions + Approval Routes +
// Validation Rules behind /governance with /modules-style top tabs.
// The three old standalone routes redirect here, preserving the tab.
const GovernancePage = lazy(() =>
  import('@/features/governance').then((m) => ({
    default: m.GovernancePage,
  })),
);
const ArchitectureMapPage = lazy(() =>
  import('@/features/architecture/ArchitectureMapPage').then((m) => ({ default: m.ArchitectureMapPage }))
);
const DataPathsPage = lazy(() =>
  import('@/features/data-paths/DataPathsPage').then((m) => ({ default: m.DataPathsPage }))
);
const ProjectIntelligencePage = lazy(() =>
  import('@/features/project-intelligence/ProjectIntelligencePage').then((m) => ({ default: m.ProjectIntelligencePage }))
);
const FileManagerPage = lazy(() =>
  import('@/features/file-manager/FileManagerPage').then((m) => ({ default: m.FileManagerPage }))
);
const SheetsIndexPage = lazy(() =>
  import('@/features/file-manager/SheetsIndexPage').then((m) => ({ default: m.SheetsIndexPage }))
);
const TrashPage = lazy(() =>
  import('@/features/file-trash/TrashPage').then((m) => ({ default: m.TrashPage }))
);
const GlobalSearchPage = lazy(() =>
  import('@/features/file-distribution').then((m) => ({ default: m.GlobalSearchPage }))
);
const TransmittalLogPage = lazy(() =>
  import('@/features/file-transmittals/TransmittalLogPage').then((m) => ({ default: m.TransmittalLogPage }))
);
const FileApprovalsRegisterPage = lazy(() =>
  import('@/features/file-approvals/FileApprovalsRegisterPage').then((m) => ({ default: m.FileApprovalsRegisterPage }))
);
const GuestIssuesPage = lazy(() =>
  import('@/features/issues/GuestIssuesPage').then((m) => ({ default: m.GuestIssuesPage }))
);
const SharePage = lazy(() =>
  import('@/features/file-manager/SharePage').then((m) => ({ default: m.SharePage }))
);
const BuyerPortalPage = lazy(() =>
  import('@/features/buyer-portal/BuyerPortalPage').then((m) => ({
    default: m.BuyerPortalPage,
  }))
);
const BidPortalPage = lazy(() =>
  import('@/features/bid-portal/BidPortalPage').then((m) => ({ default: m.BidPortalPage }))
);
// Field-worker mobile shell + PIN-redemption auth. See
// docs/architecture/FIELD_WORKER_MOBILE_DESIGN.md. Lazy-loaded in its
// own chunk so the desktop bundle is unaffected.
const FieldShellPage = lazy(() =>
  import('@/features/field/FieldShellPage').then((m) => ({
    default: m.FieldShellPage,
  }))
);
const FieldAuthPage = lazy(() =>
  import('@/features/field/FieldAuthPage').then((m) => ({
    default: m.FieldAuthPage,
  }))
);
const SnapshotsPage = lazy(() =>
  import('@/features/dashboards').then((m) => ({ default: m.SnapshotsPage }))
);
// EAC-3.1 scaffolding (RFC 35 §7) — block primitives preview. Dev-only route.
const EacDemoPage = lazy(() =>
  import('@/features/eac/pages/EacDemoPage').then((m) => ({ default: m.EacDemoPage }))
);
// EAC-3.2 — visual block editor canvas (xyflow). Per-ruleset editing UI.
const EACBlockEditorPage = lazy(() =>
  import('@/features/eac/EACBlockEditorPage').then((m) => ({ default: m.EACBlockEditorPage }))
);
// Styles Lab — internal design exploration page (modern style variants).
const StylesLabPage = lazy(() =>
  import('@/features/styles-lab/StylesLabPage').then((m) => ({ default: m.StylesLabPage }))
);

// 18-Modules Wave — Field Operations / Commercial / Schedule & Quality.
// Each module is its own lazy chunk so the boot bundle stays small.
const ServicePage = lazy(() =>
  import('@/features/service').then((m) => ({ default: m.ServicePage }))
);
const SubcontractorsPage = lazy(() =>
  import('@/features/subcontractors').then((m) => ({ default: m.SubcontractorsPage }))
);
const DispatchPage = lazy(() =>
  import('@/features/dispatch').then((m) => ({ default: m.DispatchPage }))
);
const EquipmentPage = lazy(() =>
  import('@/features/equipment').then((m) => ({ default: m.EquipmentPage }))
);
const HaulTicketsPage = lazy(() =>
  import('@/features/haul-tickets').then((m) => ({ default: m.HaulTicketsPage }))
);
const PayrollPage = lazy(() => import('@/features/payroll/PayrollPage'));
const CostBenchmarksPage = lazy(() => import('@/features/cost-benchmarks/CostBenchmarksPage'));
const CertifiedPayrollPage = lazy(
  () => import('@/features/certified-payroll/CertifiedPayrollPage')
);
const PortalPage = lazy(() =>
  import('@/features/portal').then((m) => ({ default: m.PortalPage }))
);
const PortalPaymentsPage = lazy(() =>
  import('@/features/portal').then((m) => ({ default: m.PortalPaymentsPage }))
);
const PortalHomePage = lazy(() =>
  import('@/features/portal').then((m) => ({ default: m.PortalHomePage }))
);
const ResourcesPage = lazy(() =>
  import('@/features/resources').then((m) => ({ default: m.ResourcesPage }))
);
const CapacityPlanningPage = lazy(() =>
  import('@/features/portfolio/CapacityPlanningPage').then((m) => ({
    default: m.CapacityPlanningPage,
  }))
);
const ResourceLevelingPage = lazy(() =>
  import('@/features/portfolio/ResourceLevelingPage').then((m) => ({
    default: m.ResourceLevelingPage,
  }))
);
const ContractsPage = lazy(() =>
  import('@/features/contracts').then((m) => ({ default: m.ContractsPage }))
);
const FrameworkRegisterPage = lazy(() =>
  import('@/features/framework-agreements').then((m) => ({ default: m.FrameworkRegisterPage }))
);
const FrameworkAgreementPage = lazy(() =>
  import('@/features/framework-agreements').then((m) => ({ default: m.FrameworkAgreementPage }))
);
const CentralPurchasingPage = lazy(() =>
  import('@/features/central-purchasing').then((m) => ({ default: m.CentralPurchasingPage }))
);
const CentralPurchasingBundlePage = lazy(() =>
  import('@/features/central-purchasing').then((m) => ({ default: m.BundlePage }))
);
const PaymentClockPage = lazy(() =>
  import('@/features/payment-clock').then((m) => ({ default: m.PaymentClockPage }))
);
const TaxWithholdingPage = lazy(() =>
  import('@/features/tax-withholding').then((m) => ({ default: m.TaxWithholdingPage }))
);
const ChinaTaxPage = lazy(() =>
  import('@/features/china-tax').then((m) => ({ default: m.ChinaTaxPage }))
);
const LegalEntitiesPage = lazy(() =>
  import('@/features/legal-entities').then((m) => ({ default: m.LegalEntitiesPage }))
);
const TaxRatesPage = lazy(() =>
  import('@/features/tax-rates').then((m) => ({ default: m.TaxRatesPage }))
);
const EInvoiceClearancePage = lazy(() =>
  import('@/features/einvoice-clearance').then((m) => ({ default: m.EInvoiceClearancePage }))
);
const CostMatchPage = lazy(() =>
  import('@/features/cost-match').then((m) => ({ default: m.CostMatchPage }))
);
const FullEvmPage = lazy(() =>
  import('@/features/full-evm').then((m) => ({ default: m.FullEvmPage }))
);
const FxPage = lazy(() =>
  import('@/features/fx').then((m) => ({ default: m.FxPage }))
);
const ProgressClaimDetailPage = lazy(() =>
  import('@/features/contracts').then((m) => ({ default: m.ProgressClaimDetailPage }))
);
const CRMPage = lazy(() =>
  import('@/features/crm').then((m) => ({ default: m.CRMPage }))
);
const CarbonPage = lazy(() =>
  import('@/features/carbon').then((m) => ({ default: m.CarbonPage }))
);
const PropertyDevPage = lazy(() =>
  import('@/features/property-dev').then((m) => ({ default: m.PropertyDevPage }))
);
const PropertyDevInventoryMapPage = lazy(() =>
  import('@/features/property-dev').then((m) => ({ default: m.InventoryMapPage }))
);
const MeasurementBookPage = lazy(() =>
  import('@/features/measurement-book').then((m) => ({ default: m.MeasurementBookPage }))
);
const ServiceChargesPage = lazy(() =>
  import('@/features/service-charges').then((m) => ({ default: m.ServiceChargesPage }))
);
const ServiceChargesAssociationPage = lazy(() =>
  import('@/features/service-charges').then((m) => ({ default: m.AssociationDetailPage }))
);
const AccommodationListPage = lazy(() =>
  import('@/features/accommodation').then((m) => ({
    default: m.AccommodationListPage,
  })),
);
const AccommodationDetailPage = lazy(() =>
  import('@/features/accommodation').then((m) => ({
    default: m.AccommodationDetailPage,
  })),
);
const AccommodationCalendarPage = lazy(() =>
  import('@/features/accommodation').then((m) => ({
    default: m.AccommodationCalendar,
  })),
);
const PropertyDevHouseTypeSettingsPage = lazy(() =>
  import('@/features/property-dev').then((m) => ({
    default: m.HouseTypeSettingsPage,
  }))
);
// (ValidationRulesSettingsPage now mounts inside GovernancePage — see below.)
const PropertyDevDocumentTemplatesSettingsPage = lazy(() =>
  import('@/features/property-dev').then((m) => ({
    default: m.DocumentTemplatesSettingsPage,
  })),
);
const PropertyDevPricingEnginePage = lazy(() =>
  import('@/features/property-dev').then((m) => ({
    default: m.PricingEnginePage,
  })),
);
const PropertyDevBulkOperationsPage = lazy(() =>
  import('@/features/property-dev').then((m) => ({
    default: m.BulkOperationsPage,
  })),
);
const PropertyDevCompliancePage = lazy(() =>
  import('@/features/property-dev').then((m) => ({
    default: m.CompliancePageRoute,
  })),
);
// ── Geo Hub — Cesium 3D Tiles + cross-module geo. Lazy-loaded because
// CesiumJS is ~3 MB; this keeps the main bundle untouched.
const GeoHubAdminPage = lazy(() =>
  import('@/features/geo-hub/GeoHubAdminPage').then((m) => ({ default: m.GeoHubAdminPage }))
);
const GeoHubPage = lazy(() =>
  import('@/features/geo-hub').then((m) => ({ default: m.GeoHubPage }))
);
const ProjectGeoPage = lazy(() =>
  import('@/features/geo-hub').then((m) => ({ default: m.ProjectGeoPage }))
);
const DevelopmentGeoPage = lazy(() =>
  import('@/features/geo-hub').then((m) => ({ default: m.DevelopmentGeoPage }))
);
const PropertyDevDashboardsHub = lazy(() =>
  import('@/features/property-dev/dashboards').then((m) => ({
    default: m.DashboardsHub,
  })),
);
const PropertyDevDashboardFullView = lazy(() =>
  import('@/features/property-dev/dashboards').then((m) => ({
    default: m.FullViewPage,
  })),
);
const BidManagementPage = lazy(() =>
  import('@/features/bid-management').then((m) => ({ default: m.BidManagementPage }))
);
const EstimateArchivePage = lazy(() =>
  import('@/features/estimate-archive').then((m) => ({ default: m.EstimateArchivePage })),
);
const SealPage = lazy(() => import('@/features/estimate-archive').then((m) => ({ default: m.SealPage })));
const WinLossPage = lazy(() => import('@/features/win-loss').then((m) => ({ default: m.WinLossPage })));
const SolicitationsPage = lazy(() => import('@/features/solicitations').then((m) => ({ default: m.SolicitationsPage })));
const NormsRegistryPage = lazy(() => import('@/features/norms-registry').then((m) => ({ default: m.NormsRegistryPage })));
const VariationsPage = lazy(() =>
  import('@/features/variations').then((m) => ({ default: m.VariationsPage }))
);
const ScheduleAdvancedPage = lazy(() =>
  import('@/features/schedule-advanced').then((m) => ({ default: m.ScheduleAdvancedPage }))
);
const TaktSchedulePage = lazy(() =>
  import('@/features/schedule-advanced').then((m) => ({ default: m.TaktSchedulePage }))
);
const HSEAdvancedPage = lazy(() =>
  import('@/features/hse-advanced').then((m) => ({ default: m.HSEAdvancedPage }))
);
const DailyDiaryPage = lazy(() =>
  import('@/features/daily-diary').then((m) => ({ default: m.DailyDiaryPage }))
);
const QMSPage = lazy(() =>
  import('@/features/qms').then((m) => ({ default: m.QMSPage }))
);
const SupplierCatalogsPage = lazy(() =>
  import('@/features/supplier-catalogs').then((m) => ({ default: m.SupplierCatalogsPage }))
);
const BIDashboardsPage = lazy(() =>
  import('@/features/bi-dashboards').then((m) => ({ default: m.BIDashboardsPage }))
);
const ProjectControlsPage = lazy(() =>
  import('@/features/project-controls').then((m) => ({ default: m.ProjectControlsPage }))
);
const ChangeIntelligencePage = lazy(() =>
  import('@/features/change-intelligence').then((m) => ({ default: m.ChangeIntelligencePage }))
);
const ClaimsEvidencePage = lazy(() =>
  import('@/features/claims-evidence').then((m) => ({ default: m.ClaimsEvidencePage }))
);
const ValueDashboardPage = lazy(() =>
  import('@/features/value').then((m) => ({ default: m.ValueDashboardPage }))
);
const PhoneLogPage = lazy(() => import('@/features/phonelog').then((m) => ({ default: m.PhoneLogPage })));
const ConnectorsPage = lazy(() => import('@/features/connectors').then((m) => ({ default: m.ConnectorsPage })));
const ReconciliationPage = lazy(() =>
  import('@/features/reconciliation').then((m) => ({ default: m.ReconciliationPage })),
);
const InboundCapturePage = lazy(() =>
  import('@/features/inbound').then((m) => ({ default: m.InboundCapturePage })),
);
const InboundEmailPage = lazy(() =>
  import('@/features/inbound-email').then((m) => ({ default: m.InboundEmailPage })),
);
const RetrievalPage = lazy(() => import('@/features/retrieval').then((m) => ({ default: m.RetrievalPage })));
// v4.1 — three additional P1 Slice-1 features land behind dedicated routes
// (Assembly Library was already eagerly imported by the assemblies feature
// index in its Slice-1 PR). Pages are net-new so they pile on the end of
// the lazy-import block to keep diffs surgical.
const FederationWorkspacePage = heavyLazy(() =>
  import('@/features/bim/FederationWorkspacePage').then((m) => ({ default: m.FederationWorkspacePage }))
);
const FederationsPage = lazy(() =>
  import('@/features/bim/FederationsPage').then((m) => ({ default: m.FederationsPage }))
);
const CoordinationHubPage = lazy(() =>
  import('@/features/coordination/CoordinationHubPage').then((m) => ({
    default: m.CoordinationHubPage,
  }))
);
const CPMView = lazy(() =>
  import('@/features/schedule/CPMView').then((m) => ({ default: m.CPMView }))
);
const AgentsPage = lazy(() =>
  import('@/features/ai-agents').then((m) => ({ default: m.AgentsPage }))
);
const ProjectAgentsPage = lazy(() =>
  import('@/features/ai-agents/ProjectAgentsPage').then((m) => ({ default: m.ProjectAgentsPage }))
);
const AgentRulesPage = lazy(() =>
  import('@/features/agent-rules/AgentRulesPage').then((m) => ({ default: m.AgentRulesPage }))
);
const DocumentAgentPage = lazy(() =>
  import('@/features/document-agent/DocumentAgentPage').then((m) => ({ default: m.DocumentAgentPage }))
);
const DocAssistantPage = lazy(() =>
  import('@/features/doc-assistant/DocAssistantPage').then((m) => ({ default: m.DocAssistantPage }))
);
const ProjectSkillsPage = lazy(() =>
  import('@/features/project-skills/ProjectSkillsPage').then((m) => ({ default: m.ProjectSkillsPage }))
);

// Admin/settings/assemblies — code-split out of the boot bundle.
// These pages are reachable from the sidebar but not part of the default
// landing flow, so keeping them lazy trims the initial chunk significantly
// (v4.3 audit). Deep-imported by file path to avoid pulling neighbouring
// pages via barrel re-exports.
const SettingsPage = lazy(() =>
  import('@/features/settings/SettingsPage').then((m) => ({ default: m.SettingsPage }))
);
const ModulesPage = lazy(() =>
  import('@/features/modules/ModulesPage').then((m) => ({ default: m.ModulesPage }))
);
// Packs - country and company-type packs, one page with filters and a page per pack.
const PacksPage = lazy(() =>
  import('@/features/modules/packs/PacksPage').then((m) => ({ default: m.PacksPage }))
);
const DemoChooserPage = lazy(() =>
  import('@/features/demo/DemoChooserPage').then((m) => ({ default: m.DemoChooserPage }))
);
const PackFocusPage = lazy(() =>
  import('@/features/solution_packages/PackFocusPage').then((m) => ({ default: m.PackFocusPage }))
);
const PackDetailPage = lazy(() =>
  import('@/features/modules/packs/PackDetailPage').then((m) => ({ default: m.PackDetailPage }))
);
const ModuleDeveloperGuide = lazy(() =>
  import('@/features/modules/ModuleDeveloperGuide').then((m) => ({ default: m.ModuleDeveloperGuide }))
);
const AssembliesPage = lazy(() =>
  import('@/features/assemblies/AssembliesPage').then((m) => ({ default: m.AssembliesPage }))
);
const AssemblyEditorPage = lazy(() =>
  import('@/features/assemblies/AssemblyEditorPage').then((m) => ({ default: m.AssemblyEditorPage }))
);
const AssemblyLibraryPage = lazy(() =>
  import('@/features/assemblies/AssemblyLibraryPage').then((m) => ({ default: m.AssemblyLibraryPage }))
);
const CreateAssemblyPage = lazy(() =>
  import('@/features/assemblies/CreateAssemblyPage').then((m) => ({ default: m.CreateAssemblyPage }))
);
const ImportDatabasePage = lazy(() =>
  import('@/features/costs/ImportDatabasePage').then((m) => ({ default: m.ImportDatabasePage }))
);
const OnboardingEntry = lazy(() =>
  import('@/features/menu-studio/OnboardingEntry').then((m) => ({ default: m.OnboardingEntry }))
);
const LoginPageNext = lazy(() =>
  import('@/features/auth/LoginPageNext').then((m) => ({ default: m.LoginPageNext }))
);
const SamlCallbackPage = lazy(() =>
  import('@/features/auth/SamlCallback').then((m) => ({ default: m.SamlCallback }))
);
const OidcCallbackPage = lazy(() =>
  import('@/features/auth/OidcCallback').then((m) => ({ default: m.OidcCallback }))
);
const QuickEstimatePage = lazy(() =>
  import('@/features/ai/QuickEstimatePage').then((m) => ({ default: m.QuickEstimatePage }))
);
const AiEstimatorPage = lazy(() =>
  import('@/features/ai-estimator/AiEstimatorPage').then((m) => ({ default: m.AiEstimatorPage }))
);

// Rarely-visited or heavy secondary pages — moved out of the initial
// `index` bundle (was eager via barrel imports, ~1.4 MB chunk; these
// surfaces are not part of the post-login landing flow).
const CostsPage = lazy(() =>
  import('@/features/costs').then((m) => ({ default: m.CostsPage }))
);
const CostExplorerPage = lazy(() =>
  import('@/features/cost-explorer').then((m) => ({ default: m.CostExplorerPage }))
);
// v10.7.0 estimating modules
const RomEstimatePage = lazy(() =>
  import('@/features/rom-estimate').then((m) => ({ default: m.RomEstimatePage }))
);
const EstimateBasisPage = lazy(() =>
  import('@/features/estimate-basis').then((m) => ({ default: m.EstimateBasisPage }))
);
const EstimateCopilotPage = lazy(() =>
  import('@/features/estimate-copilot').then((m) => ({ default: m.EstimateCopilotPage }))
);
const PriceIndexPage = lazy(() =>
  import('@/features/price-index').then((m) => ({ default: m.PriceIndexPage }))
);
const ResourceIndexPage = lazy(() =>
  import('@/features/price-index').then((m) => ({ default: m.ResourceIndexPage }))
);
const LaborRatesPage = lazy(() =>
  import('@/features/labor-rates').then((m) => ({ default: m.LaborRatesPage }))
);
const ResourceSummaryPage = lazy(() =>
  import('@/features/resource-summary').then((m) => ({ default: m.ResourceSummaryPage }))
);
const PreliminariesPage = lazy(() =>
  import('@/features/preliminaries').then((m) => ({ default: m.PreliminariesPage }))
);
const AllowancesPage = lazy(() =>
  import('@/features/allowances').then((m) => ({ default: m.AllowancesPage }))
);
const DesignOptionsPage = lazy(() => import('@/features/design-options'));
const DesignManagementPage = lazy(() =>
  import('@/features/design_management/DesignManagementPage').then((m) => ({ default: m.DesignManagementPage }))
);
const TeamsPage = lazy(() => import('@/features/teams'));
const FormworkPage = lazy(() => import('@/features/formwork'));
const WasteFactorsPage = lazy(() =>
  import('@/features/waste-factors').then((m) => ({ default: m.WasteFactorsPage }))
);
const CuttingPage = lazy(() =>
  import('@/features/cutting').then((m) => ({ default: m.CuttingPage }))
);
const NormExpansionPage = lazy(() =>
  import('@/features/norm-expansion').then((m) => ({ default: m.NormExpansionPage }))
);
// v10.6.0 modules
const PrefabPage = lazy(() =>
  import('@/features/prefab').then((m) => ({ default: m.PrefabPage }))
);
const CvrPage = lazy(() =>
  import('@/features/cvr').then((m) => ({ default: m.CvrPage }))
);
const SiteLogisticsPage = lazy(() =>
  import('@/features/site-logistics').then((m) => ({ default: m.SiteLogisticsPage }))
);
const CommissioningPage = lazy(() =>
  import('@/features/commissioning').then((m) => ({ default: m.CommissioningPage }))
);
const LocalChargesPage = lazy(() =>
  import('@/features/local-charges').then((m) => ({ default: m.LocalChargesPage }))
);
const ProductSpecsPage = lazy(() =>
  import('@/features/product-specs').then((m) => ({ default: m.ProductSpecsPage }))
);
const EsgPage = lazy(() =>
  import('@/features/esg').then((m) => ({ default: m.EsgPage }))
);
const FormsPage = lazy(() =>
  import('@/features/forms').then((m) => ({ default: m.FormsPage }))
);
const ValidationPage = lazy(() =>
  import('@/features/validation').then((m) => ({ default: m.ValidationPage }))
);
const QuantitiesPage = lazy(() =>
  import('@/features/quantities').then((m) => ({ default: m.QuantitiesPage }))
);
const IntegrationsPage = lazy(() =>
  import('@/features/integrations').then((m) => ({ default: m.IntegrationsPage }))
);
const AboutPage = lazy(() =>
  import('@/features/about/AboutPage').then((m) => ({ default: m.AboutPage }))
);
const AiTransparencyPage = lazy(() =>
  import('@/features/about/AiTransparencyPage').then((m) => ({ default: m.AiTransparencyPage }))
);
const HowItWorksPage = lazy(() => import('@/features/help/HowItWorksPage'));
// Cases (playbooks) - cross-module, end-to-end guided scenarios. Lazy so the
// playbook data + runner stay out of the boot bundle.
const CasesPage = lazy(() =>
  import('@/features/cases').then((m) => ({ default: m.CasesPage }))
);
// Videos - tutorial and training videos. Lazy: the page is a list of posters,
// and nothing on it is needed at boot.
const VideosPage = lazy(() =>
  import('@/features/videos').then((m) => ({ default: m.VideosPage }))
);
// Courses and guides of the Academy: a catalogue of links, loaded on demand.
const CoursesPage = lazy(() =>
  import('@/features/videos/CoursesPage').then((m) => ({ default: m.CoursesPage }))
);
// The case editor, split from the hub: most readers never author one.
const CaseEditorPage = lazy(() =>
  import('@/features/cases').then((m) => ({ default: m.CaseEditorPage }))
);
// Inside track - backers-only early-look panel (donation perk). Lazy so the
// changelog it reuses does not weigh down the boot bundle.
const InsidePage = lazy(() =>
  import('@/features/inside').then((m) => ({ default: m.InsidePage }))
);

// Module UIs that sit behind their backend counterpart (no data without
// the backend module enabled).
const JobsPage = lazy(() =>
  import('@/features/jobs').then((m) => ({ default: m.JobsPage }))
);
const WorkflowsPage = lazy(() =>
  import('@/features/enterprise-workflows').then((m) => ({ default: m.WorkflowsPage }))
);
const RebarSchedulePage = lazy(() =>
  import('@/features/rebar-schedule').then((m) => ({ default: m.RebarSchedulePage }))
);
const RebarMemberPage = lazy(() =>
  import('@/features/rebar-schedule').then((m) => ({ default: m.MemberPage }))
);
const RFQBiddingPage = lazy(() =>
  import('@/features/rfq-bidding').then((m) => ({ default: m.RFQBiddingPage }))
);
const RequestWorkspacePage = lazy(() =>
  import('@/features/rfq-bidding/workspace').then((m) => ({ default: m.RequestWorkspacePage }))
);
const TendersPage = lazy(() =>
  import('@/features/tenders').then((m) => ({ default: m.TendersPage }))
);
const TenderCardPage = lazy(() =>
  import('@/features/tenders').then((m) => ({ default: m.TenderCardPage }))
);
const LegacyTenderRedirect = lazy(() =>
  import('@/features/tenders').then((m) => ({ default: m.LegacyTenderRedirect }))
);
const TenderEditRedirect = lazy(() =>
  import('@/features/tenders').then((m) => ({ default: m.TenderEditRedirect }))
);
const SavedViewsPage = lazy(() =>
  import('@/features/saved-views').then((m) => ({ default: m.SavedViewsPage }))
);

// CPMView is keyed by the schedule it analyses, so the route reads :id and
// forwards it through. Kept as a tiny inline component to avoid bloating
// the schedule feature with a route-wrapper that only exists for App.tsx.
function CPMViewRoute() {
  const { id } = useParams<{ id: string }>();
  if (!id) return null;
  return <CPMView scheduleId={id} />;
}

function LoadingScreen() {
  return (
    <div className="flex h-screen items-center justify-center bg-surface-secondary">
      <div className="flex flex-col items-center gap-3 animate-fade-in">
        <BrandLockup size="lg" animate />
        <div className="h-1 w-16 overflow-hidden rounded-full bg-surface-secondary">
          <div className="h-full w-8 animate-shimmer rounded-full bg-oe-blue opacity-60" />
        </div>
      </div>
    </div>
  );
}

// Small inline loader for lazy page chunks — shown inside the main content
// area while the layout (sidebar + header) stays visible. Prevents the
// full-screen dark flash when navigating between code-split routes (e.g.
// clicking a notification that links to /tasks or /cde).
// A page-shaped placeholder (title, toolbar, table) so content lands where the
// skeleton stood instead of pushing the page down.
function PageLoadingInline() {
  const { t } = useTranslation();
  return (
    <div className="flex min-h-[60vh] flex-col gap-4 p-1" role="status" aria-busy="true">
      <span className="sr-only">{t('common.loading', { defaultValue: 'Loading...' })}</span>
      <div className="h-7 w-56 animate-pulse rounded-md bg-surface-secondary" aria-hidden />
      <div className="flex gap-2" aria-hidden>
        <div className="h-9 w-64 animate-pulse rounded-md bg-surface-secondary" />
        <div className="h-9 w-28 animate-pulse rounded-md bg-surface-secondary" />
        <div className="ms-auto h-9 w-32 animate-pulse rounded-md bg-surface-secondary" />
      </div>
      <SkeletonTable rows={8} columns={6} />
    </div>
  );
}

function RequireAuth({ children }: { children: React.ReactNode }) {
  const isAuthenticated = useAuthStore((s) => s.isAuthenticated);
  const location = useLocation();
  if (!isAuthenticated) {
    // Preserve intended destination so the user lands where they wanted
    // after signing in (BUG-047). Avoids the "bookmarked /boq then sent
    // back to /" UX papercut.
    const next = `${location.pathname}${location.search}`;
    const qs = next && next !== '/' ? `?next=${encodeURIComponent(next)}` : '';
    return <Navigate to={`/login${qs}`} replace />;
  }
  return <>{children}</>;
}

// Lets each page hand its header title up to the persistent AppShell.
const PageTitleContext = createContext<(title: string) => void>(() => {});

// The persistent application shell.  Previously every protected route's element
// was `<P title><Page/></P>`, and because <AppLayout> (the sidebar + header)
// lived INSIDE each route element, React Router tore the whole chrome down and
// rebuilt it on every navigation — the same per-route remount that forced
// ProductTour out of AppLayout (see AppLayout's BUG-UI02 note) and that made
// each module feel slow to open.  AppShell hoists AppLayout above the router
// <Outlet/> so the sidebar + header mount exactly once and only the page area
// swaps.  The inner ErrorBoundary is keyed by pathname so a crashed page
// recovers on the next navigation, matching the old per-route boundary; the
// Suspense boundary stays mounted so the v7 startTransition smooth-nav keeps
// the previous page on screen while the next chunk loads.
//
// Hoisting AppLayout also hoisted it ABOVE the only boundary, which meant every
// crash originating in the chrome itself was uncatchable by construction: the
// Header's project picker calling `.filter` on a 200 that answered with an
// object took the entire document blank, sidebar and header included, because
// nothing between it and the root caught the throw.  So the chrome stays
// hoisted — the per-navigation teardown it fixed was real — and gets its own
// boundary wrapped around it.  The two nest rather than compete: React hands a
// throw to the nearest boundary below it, so a page crash still stops at the
// keyed inner one with the chrome intact, and the outer one only ever sees an
// error the chrome itself raised.  That outer boundary has no key and no
// surviving navigation to escape through, hence `scope="app"`, whose recovery
// action reloads the document instead of re-rendering the shell that just
// failed.  It sits under RequireAuth on purpose: above it, a crashing shell
// would show a signed-out visitor a recovery card where the /login redirect
// belongs.
function AppShell() {
  const [title, setTitle] = useState('');
  const location = useLocation();
  return (
    <RequireAuth>
      <ErrorBoundary scope="app">
        <AppLayout title={title}>
          <Suspense fallback={<PageLoadingInline />}>
            {/* "Videos for this step": renders nothing on a screen with no
                videos, and a failure in it must never take the page down. */}
            <ErrorBoundary key={`videos:${location.pathname}`} fallback={null}>
              <ModuleVideosSlot />
            </ErrorBoundary>
            <ErrorBoundary key={location.pathname}>
              <PageTitleContext.Provider value={setTitle}>
                <Outlet />
              </PageTitleContext.Provider>
            </ErrorBoundary>
          </Suspense>
        </AppLayout>
      </ErrorBoundary>
    </RequireAuth>
  );
}

// Per-page wrapper kept at every route call site.  It no longer builds its own
// layout — it just publishes the page's header title to the surrounding
// AppShell.  useLayoutEffect runs before paint so the heading swaps without a
// visible flash of the previous page's title.
function P({ title, children }: { title: string; children: React.ReactNode }) {
  const setTitle = useContext(PageTitleContext);
  useLayoutEffect(() => {
    setTitle(title);
  }, [setTitle, title]);
  // Pages under /projects/:projectId answer a gone project with one message.
  // The project page itself keeps its own not-found state, which also cleans
  // the recent-items list.
  const { projectId } = useParams();
  const isProjectPage = useMatch('/projects/:projectId') !== null;
  if (projectId && !isProjectPage) return <ProjectRouteGate projectId={projectId}>{children}</ProjectRouteGate>;
  return <>{children}</>;
}

/** /bim/rules is one page with two halves: the quantity rules and the
 *  compliance requirements (`?mode=requirements`, or a tab picked on the page,
 *  which the page writes as `?tab=`). The top bar names the half on screen,
 *  read from the URL by the same function the page uses. It reads as if every
 *  tab were available: the page strips a tab or mode whose module is off, so
 *  the URL it leaves names a half it shows. Both branches are the same
 *  element type, so switching half does not remount. */
function BimRulesRoute() {
  const params = new URLSearchParams(useLocation().search);
  return rulesTabFromParams(params, { requirements: true, ruleLibrary: true }) !== 'quantity_rules'
    ? <P title="BIM Rules"><BIMQuantityRulesPage /></P>
    : <P title="Quantity Rules"><BIMQuantityRulesPage /></P>;
}

/** Mounts global keyboard shortcuts, the shortcuts help dialog, and the command palette. */
function GlobalShortcuts() {
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  const [paletteOpen, setPaletteOpen] = useState(false);

  const handleToggleShortcuts = useCallback(() => {
    setShortcutsOpen((prev) => !prev);
  }, []);

  // The `/` shortcut for search is already handled by Header's own keydown
  // listener, so we pass a no-op here to avoid duplicate triggers.
  const noop = useCallback(() => {}, []);

  useKeyboardShortcuts({
    onOpenSearch: noop,
    onToggleShortcutsDialog: handleToggleShortcuts,
  });

  // Ctrl+K / Cmd+K to open command palette
  // / to open command palette (when not typing)
  // Note: Ctrl+N / Ctrl+Shift+N are reserved by the browser (new window/incognito)
  // and cannot be intercepted reliably — use the `n p` two-key sequence instead.
  // Ctrl+Shift+V is reserved for Excel paste in BOQ Editor — don't bind it globally.

  const openGlobalSearch = useGlobalSearchStore((s) => s.openModal);
  const toggleGlobalSearch = useGlobalSearchStore((s) => s.toggleModal);
  const closeGlobalSearch = useGlobalSearchStore((s) => s.closeModal);

  // The command palette (Ctrl+K, local state) and the global semantic search
  // modal (Ctrl+Shift+K, zustand) are two separate launcher surfaces that both
  // render at z-[60]. The palette uses createPortal to document.body and sits
  // later in the DOM, so when both are open it paints on top of the search
  // modal. Keep them mutually exclusive: opening one closes the other in both
  // directions.
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      const mod = e.ctrlKey || e.metaKey;
      const tag = (e.target as HTMLElement)?.tagName;
      const isTextField =
        tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT';

      // Cmd/Ctrl+Shift+K → semantic search modal (cross-module vector search).
      // Bound BEFORE the plain Cmd+K branch so the shift modifier short-
      // circuits the navigation palette.  Works even from text fields so
      // estimators can trigger semantic search while editing a BOQ row.
      if (mod && e.shiftKey && (e.key === 'K' || e.key === 'k')) {
        e.preventDefault();
        // If the search is currently closed it is about to open, so close the
        // command palette to keep the two launchers mutually exclusive. Read
        // the live store state since toggleModal() does not return the result.
        if (!useGlobalSearchStore.getState().open) {
          setPaletteOpen(false);
        }
        toggleGlobalSearch();
        return;
      }

      if (isTextField) return;

      if (mod && e.key === 'k') {
        e.preventDefault();
        setPaletteOpen((prev) => {
          const next = !prev;
          // Opening the palette closes the global search modal.
          if (next) closeGlobalSearch();
          return next;
        });
      }
      if (e.key === '/' && !mod) {
        e.preventDefault();
        // Opening the palette closes the global search modal.
        closeGlobalSearch();
        setPaletteOpen(true);
      }
    };
    document.addEventListener('keydown', handler);
    return () => document.removeEventListener('keydown', handler);
  }, [toggleGlobalSearch, openGlobalSearch, closeGlobalSearch]);

  return (
    <>
      <ShortcutsDialog open={shortcutsOpen} onClose={() => setShortcutsOpen(false)} />
      <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} />
      <TableEnhancerHost />
      <ChecksPanel />
      <GlobalSearchModal />
    </>
  );
}

// Run once at module load — synchronous, before any render
useAuthStore.getState().loadFromStorage();
useThemeStore.getState().init();
// The boot script in index.html already painted the style; this re-asserts it
// from the store in case that script was stripped by a proxy or an embedder.
applyAppearance(useAppearanceStore.getState().effective);
applyMenu(useAppearanceStore.getState().menu);
applyComfort(readComfort());

// Refresh the authoritative role from the server so a user whose role was
// changed by an admin sees the correct UI immediately on the next page load,
// without waiting for their token to expire (RBAC stale-role fix).
// Fire-and-forget — a network failure here is non-fatal; the JWT-decoded role
// remains available as a fallback.
useAuthStore.getState().syncRoleFromServer();

// Initialize the anonymized error logger (global handlers for unhandled errors)
initErrorLogger();

// Inject DDC origin meta tags + subtle console banner. These provide
// provenance fingerprints: if someone clones the UI and serves it
// unmodified, the meta tags and console message are direct evidence of
// the origin. Removing them is not a functional break, but does prove
// the distribution was tampered with.
if (typeof document !== 'undefined') {
  ddcInjectMeta();
}
if (typeof window !== 'undefined' && typeof console !== 'undefined') {
  try {
    // eslint-disable-next-line no-console
    console.info(
      `%c${DDC_ORIGIN}%c · DataDrivenConstruction · datadrivenconstruction.io`,
      'color:#0071E3;font-weight:700',
      'color:#64748b',
    );
  } catch { /* noop */ }
}

/** Keeps <html dir="..."> and lang attribute in sync with the active i18n language. */
function useDocumentDirection() {
  const { i18n } = useTranslation();

  // Set dir immediately on mount (not just on language change)
  useEffect(() => {
    const lang = getLanguageByCode(i18n.language);
    const dir = (lang && 'dir' in lang && lang.dir === 'rtl') ? 'rtl' : 'ltr';
    document.documentElement.dir = dir;
    document.documentElement.lang = i18n.language;
  }, [i18n.language]);

  // Also listen for runtime language changes
  useEffect(() => {
    const handler = (lng: string) => {
      const lang = getLanguageByCode(lng);
      const dir = (lang && 'dir' in lang && lang.dir === 'rtl') ? 'rtl' : 'ltr';
      document.documentElement.dir = dir;
      document.documentElement.lang = lng;
    };
    i18n.on('languageChanged', handler);
    return () => { i18n.off('languageChanged', handler); };
  }, [i18n]);
}

export default function App() {
  const isAuthenticated = useAuthStore((s) => s.isAuthenticated);
  useDocumentDirection();
  // The Simple / Advanced menu mode: the user's stored choice, or while there
  // is none a default derived from the company profile.
  useViewModeDefault();

  // DDC-CWICR-OE integrity verification
  if (typeof window !== 'undefined') {
    (window as any).__ddc_oe = ddcVerifyIntegrity();
  }

  // Desktop shell: outbound links (docs, GitHub, marketing site, contact mail)
  // must be handed to the OS browser, because the webview swallows a
  // target="_blank" anchor and nothing opens. Install the one global click
  // handler once on mount. No-op in a normal web build.
  useEffect(() => {
    installDesktopExternalLinks();
  }, []);

  // Pull the user's saved custom-unit catalogue once after auth resolves.
  // Fire-and-forget — the BOQ Unit dropdown still works from localStorage
  // before this completes; the server merge just keeps it consistent across
  // browsers and sessions.
  useEffect(() => {
    if (!isAuthenticated) return;
    void syncCustomUnitsFromServer();
    // Per-user module info-card collapse state, so a card the user collapsed
    // (into the pill next to "How it works") stays collapsed on every browser
    // and device, not just the one they clicked on.
    void hydrateInfoBlocksFromServer();
  }, [isAuthenticated]);

  // Pull the workspace white-label brand from the server so it follows the user
  // to any browser, not just the one an admin set it on (issue #272). Public
  // endpoint, best-effort: the sidebar paints instantly from localStorage and
  // this reconciles. Re-run after auth changes so a freshly signed-in user
  // immediately sees their workspace brand.
  useEffect(() => {
    void useBrandingStore.getState().hydrateFromServer();
    // Account-level preferences are a user-scoped endpoint, so only pull them
    // once the user is authenticated. Firing this before sign-in 401s on
    // /v1/users/me/preferences/ and, though the store swallows the error, the
    // failed request still lands in the in-app bug-report buffer (issue #340).
    if (isAuthenticated) {
      void usePreferencesStore.getState().hydrateFromServer();
    }
  }, [isAuthenticated]);

  // Enabled modules are saved per account, so a new browser has to ask for
  // them before routes of locally-off modules can answer (they wait meanwhile).
  useEffect(() => {
    if (isAuthenticated) void useModuleStore.getState().syncFromServer();
    else useModuleStore.getState().resetServerLoaded();
  }, [isAuthenticated]);

  // Onboarding-tour migration (one-shot). The app used to mount two
  // parallel tour systems — `OnboardingTour` (storage key
  // `oe_tour_completed`, underscore) and `ProductTour` (storage key
  // `oe.tour_completed`, dot). A user dismissing one would still see
  // the other pop on the next page. We've collapsed onto ProductTour
  // alone; this effect ports the legacy dismissed-flag forward so a
  // returning user who already saw the old tour doesn't see the new
  // one again. The legacy key is then deleted so the migration runs
  // exactly once per browser.
  useEffect(() => {
    try {
      const legacy = localStorage.getItem('oe_tour_completed');
      if (legacy !== null) {
        const current = localStorage.getItem('oe.tour_completed');
        if (current === null) {
          localStorage.setItem('oe.tour_completed', legacy);
        }
        localStorage.removeItem('oe_tour_completed');
      }
    } catch {
      /* localStorage unavailable — non-fatal, ProductTour falls back
         to server-side tour-state on next mount. */
    }
  }, []);

  // Dynamic routes from the module registry (lazy-loaded)
  const moduleRoutes = useModuleRouteElements({ Wrapper: P });

  // A new tab is asking the open ones for their sign-in. Every route branches
  // on isAuthenticated, so none renders yet: the login page would flash, and
  // the desktop first-run check would read storage before the answer lands.
  const authPending = useAuthStore((s) => s.authPending);
  if (authPending) return <LoadingScreen />;

  return (
    <Suspense fallback={<LoadingScreen />}>
      {/* Route-transition pending feedback: a navigation commits inside a
          transition, so the old page stays on screen while a lazy chunk
          loads and nothing on screen moves. This binder
          drives the top progress bar + sidebar row spinner for the gap
          between history push and location commit (navigationProgress.ts). */}
      <NavigationProgress />
      <OfflineBanner />
      <DesktopPortBanner />
      {isAuthenticated && <GlobalShortcuts />}
      {/* First-run product tour — 8-step spotlight walk-through. Always
          mounted (for authenticated users) but renders nothing unless
          active; auto-starts on the dashboard the first time a user
          logs in (gated by `oe.tour_completed` in localStorage) and
          listens for the `oe:start-tour` window event so the
          WhatsNewCard / Help menu can (re-)launch it on demand.

          UX-audit collapse: the older `OnboardingTour` (storage key
          `oe_tour_completed`, no dot) used to be mounted here in
          parallel — dismissing one still let the other pop on the
          next page. ProductTour now owns the global tour surface;
          a one-shot legacy-key migration in the effect above
          forwards a dismissed flag from the old storage key so
          returning users don't see the tour again. The
          `OnboardingTour` component still ships for per-feature
          custom tours (e.g. Pipelines page), but is no longer mounted
          globally. */}
      {isAuthenticated && <ProductTour />}
      <Routes>
        {/* Public share-link landing page — no auth required, no app shell */}
        <Route path="/share/:token" element={<SharePage />} />
        <Route path="/share/issues/:token" element={<GuestIssuesPage />} />

        {/* Public buyer-portal landing page — magic-link auth only, no app shell */}
        <Route path="/buyer-portal/:token" element={<BuyerPortalPage />} />

        {/* Public subcontractor price-entry link - the token is the credential,
            no login, no app shell. Raw fetch only, never the JWT client. It
            lives under /tendering/ because the production proxy forwards an
            allowlist of top-level segments and `tendering` is already on it. */}
        <Route
          path="/tendering/bid/:token"
          element={
            <Suspense fallback={<LoadingScreen />}>
              <BidPortalPage />
            </Suspense>
          }
        />

        {/* Public subcontractor payment portal — magic-link session, no app
            shell. ?token=<magic-link> deep-links straight to the submit form
            after auth; a return visit reuses the stored session token. */}
        <Route path="/portal/payments" element={<PortalPaymentsPage />} />

        {/* Public generic client / partner portal landing - magic-link
            session, no app shell. The default landing for every non-payment
            role; honours an inviter-chosen redirect_path, else shows a
            role-aware view (projects + progress reports, plus change orders /
            tickets per role). */}
        <Route path="/portal/home" element={<PortalHomePage />} />

        {/* Field-worker mobile shell — bottom-nav layout, no desktop sidebar.
            `/field/{token}` is the SMS magic-link PIN-redemption screen; it
            consumes the link and routes to `/field`, the four-tab shell.
            Both are session-driven (no JWT) and degrade gracefully to a
            signed-out hint when no field session is present.
            See docs/architecture/FIELD_WORKER_MOBILE_DESIGN.md */}
        <Route
          path="/field/:token"
          element={
            <Suspense fallback={<LoadingScreen />}>
              <FieldAuthPage />
            </Suspense>
          }
        />
        <Route
          path="/field"
          element={
            <Suspense fallback={<LoadingScreen />}>
              <FieldShellPage />
            </Suspense>
          }
        />

        {/* Auth — public */}
        <Route path="/login" element={isAuthenticated ? <AuthedHome /> : <LoginPage />} />
        <Route path="/login-next" element={isAuthenticated ? <AuthedHome /> : <Suspense fallback={<LoadingScreen />}><LoginPageNext /></Suspense>} />
        <Route path="/register" element={isAuthenticated ? <AuthedHome /> : <RegisterPage />} />
        <Route path="/auth/oidc/callback" element={<Suspense fallback={<LoadingScreen />}><OidcCallbackPage /></Suspense>} />
        <Route path="/auth/saml/callback" element={<Suspense fallback={<LoadingScreen />}><SamlCallbackPage /></Suspense>} />
        <Route path="/forgot-password" element={isAuthenticated ? <AuthedHome /> : <ForgotPasswordPage />} />
        {/* The password-reset email links here (backend users/service.py).
            Rendered signed in or not: AuthedHome would forward to the
            dashboard and drop the token, and signing out on arrival would let
            any link end a session. The page drops the local session itself
            once the reset succeeds. */}
        <Route path="/auth/reset" element={<ResetPasswordPage />} />
        {/* Sign-up confirmation link (emailed, or copied by an admin from Users). */}
        <Route path="/auth/verify-email" element={<VerifyEmailPage />} />

        {/* Onboarding — full-screen, no layout */}
        <Route path="/onboarding" element={
          <RequireAuth><Suspense fallback={<LoadingScreen />}><OnboardingEntry /></Suspense></RequireAuth>
        } />

        {/* App — all protected, all real pages.  Every route below shares one
            persistent <AppShell/> (sidebar + header mount once); the matched
            page renders into its <Outlet/>.  RequireAuth lives in AppShell, so
            the inner per-page `<P>` only sets the header title now. */}
        <Route element={<AppShell />}>
        {/* BUG-215 — authenticated users hitting `/` land on the dashboard
            (the canonical post-login surface). Unauthenticated users fall
            through to RequireAuth in AppShell and are bounced to /login
            (preserving the marketing-flavoured public landing path). */}
        <Route
          path="/"
          element={
            isAuthenticated
              ? <Navigate to={landingPath()} replace />
              : <P title="Dashboard"><DashboardPage /></P>
          }
        />

        <Route path="/ai-estimate" element={<P title="AI Quick Estimate"><QuickEstimatePage /></P>} />
        <Route path="/ai-estimator" element={<P title="AI Estimate Builder"><AiEstimatorPage /></P>} />
        <Route path="/ai-agents" element={<P title="AI Agents"><AgentsPage /></P>} />
        <Route path="/ai-agents/catalogue" element={<P title="Project Agents"><ProjectAgentsPage /></P>} />
        <Route path="/ai-agents/rules" element={<P title="Agent rules"><AgentRulesPage /></P>} />
        <Route path="/ai-agents/document" element={<P title="Document agent"><DocumentAgentPage /></P>} />
        <Route path="/document-assistant" element={<P title="Document Assistant"><DocAssistantPage /></P>} />
        <Route path="/project-skills" element={<P title="Project Skills"><ProjectSkillsPage /></P>} />
        <Route path="/advisor" element={<AdvisorRedirect />} />
        <Route path="/ai-agents/proposals" element={<P title="Agent proposals"><AgentProposalsPage /></P>} />
        <Route path="/chat" element={<P title="AI Chat"><ERPChatPage /></P>} />
        <Route path="/chat/admin" element={<P title="Chat Observability"><ERPChatAdminStatsPage /></P>} />
        <Route path="/cad-takeoff" element={<Navigate to="/data-explorer" replace />} />
        <Route path="/cad-explorer" element={<Navigate to="/data-explorer" replace />} />
        {/* #149: this literal is both the browser-tab title and the lookup key
            into Header's TITLE_I18N_MAP. Renaming it here without renaming the
            map entry drops the lookup to `t(title, { defaultValue: title })`,
            which ships the English string to all 28 other locales and throws
            nothing. The two move together. */}
        <Route path="/data-explorer" element={<P title="CAD-BIM BI Explorer"><CadDataExplorerPage /></P>} />
        <Route path="/match-elements" element={<P title="Match Elements"><MatchElementsPage /></P>} />
        <Route path="/pointcloud" element={<P title="Point Cloud"><PointCloudPage /></P>} />
        {/* The sidebar has linked to /pipelines since the module landed, and the
            feature is complete (page, canvas, store, templates, api), but the
            route was never declared, so the menu entry went nowhere. It only
            shows for an advanced user who installed an opt-in module, which is
            why it went unreported for so long. */}
        <Route path="/pipelines" element={<P title="Pipelines"><PipelinesPage /></P>} />
        <Route path="/bim" element={<P title="BIM Viewer"><BIMPage /></P>} />
        <Route path="/bim/federations" element={<P title="BIM Federations"><FederationsPage /></P>} />
        <Route path="/bim/federations/:federationId" element={<P title="Federation workspace"><FederationWorkspacePage /></P>} />
        <Route path="/bim/rules" element={<BimRulesRoute />} />
        {/* Legacy alias — must come BEFORE /bim/:modelId so the literal
            "quantity-rules" segment isn't swallowed as a UUID model id. */}
        <Route path="/bim/quantity-rules" element={<Navigate to="/bim/rules" replace />} />
        <Route path="/clash" element={<P title="Clash Detection"><ClashDetectionPage /></P>} />
        <Route path="/clash/profiles" element={<P title="Clash Profiles"><ClashProfileManager /></P>} />
        <Route path="/projects/:projectId/clash/profiles" element={<P title="Clash Profiles"><ClashProfileManager /></P>} />
        <Route path="/coordination" element={<P title="Model Coordination"><CoordinationHubPage /></P>} />
        <Route path="/bcf" element={<P title="Model Issues"><BcfPage /></P>} />
        <Route path="/model-review" element={<P title="Model Review"><ModelReviewPage /></P>} />
        <Route path="/plan-room" element={<P title="Plan Room"><PlanRoomPage /></P>} />
        <Route path="/drawing-compare" element={<P title="Revision Compare"><DrawingComparePage /></P>} />
        <Route path="/progress" element={<P title="Progress"><ProgressPage /></P>} />
        <Route path="/progress/zones" element={<P title="Progress by zone"><LocationsPage /></P>} />
        <Route path="/assets" element={<P title="Asset Register"><AssetsPage /></P>} />
        <Route path="/bim/:modelId" element={<P title="BIM Viewer"><BIMPage /></P>} />
        <Route path="/projects/:projectId/bim" element={<P title="BIM Viewer"><BIMPage /></P>} />
        <Route path="/projects/:projectId/bim/:modelId" element={<P title="BIM Viewer"><BIMPage /></P>} />

        <Route path="/projects" element={<P title="Projects"><ProjectsPage /></P>} />
        <Route path="/projects/new" element={<P title="New Project"><CreateProjectPage /></P>} />
        <Route path="/projects/:projectId" element={<P title="Project"><ProjectDetailPage /></P>} />
        <Route path="/projects/:projectId/quality-concept" element={<P title="Quality concept"><QualityConceptPage /></P>} />
        <Route path="/projects/:projectId/hse-frame" element={<P title="HSE frame"><HseFramePage /></P>} />
        <Route path="/projects/:projectId/settings" element={<P title="Project Settings"><ProjectSettingsPage /></P>} />
        <Route path="/projects/:projectId/timeline" element={<P title="Project Timeline"><TimelinePage /></P>} />
        <Route path="/projects/:projectId/boq/new" element={<P title="New BOQ"><CreateBOQPage /></P>} />
        <Route path="/projects/:projectId/boq" element={<P title="Bill of Quantities"><BOQListPage /></P>} />

        <Route path="/boq" element={<P title="Bill of Quantities"><BOQListPage /></P>} />
        <Route path="/boq/:boqId" element={<P title="BOQ Editor"><BOQEditorPage /></P>} />
        <Route path="/boq/:boqId/offer" element={<P title="Customer offer"><OfferPage /></P>} />
        <Route path="/boq/:boqId/owner-schedule" element={<P title="Owner bid schedule"><OwnerSchedulePage /></P>} />
        <Route path="/templates" element={<P title="BOQ Templates"><TemplatesPage /></P>} />
        <Route path="/templates/:templateId" element={<P title="BOQ Template"><TemplateEditorPage /></P>} />

        <Route path="/costs" element={<P title="Cost Database"><CostsPage /></P>} />
        <Route path="/costs/import" element={<P title="Import Cost Database"><ImportDatabasePage /></P>} />

        <Route path="/catalog" element={<P title="Resource Catalog"><CatalogPage /></P>} />
        <Route path="/project-catalogue" element={<P title="Project Catalogue"><ProjectCataloguePage /></P>} />
        <Route path="/cost-explorer" element={<P title="Cost Explorer"><CostExplorerPage /></P>} />

        <Route path="/rom-estimate" element={<P title="Conceptual Estimate"><RomEstimatePage /></P>} />
        <Route path="/estimate-copilot" element={<P title="Estimate Copilot"><EstimateCopilotPage /></P>} />
        <Route path="/estimate-basis" element={<P title="Basis of Estimate"><EstimateBasisPage /></P>} />
        <Route path="/preliminaries" element={<P title="Preliminaries"><PreliminariesPage /></P>} />
        <Route path="/allowances" element={<P title="Allowances"><AllowancesPage /></P>} />
        <Route path="/design-options" element={<P title="Design Options"><DesignOptionsPage /></P>} />
        <Route path="/formwork" element={<P title="Formwork"><FormworkPage /></P>} />
        <Route path="/price-index" element={<P title="Price Index"><PriceIndexPage /></P>} />
        <Route path="/price-index/resource-index" element={<P title="Resource-index estimate"><ResourceIndexPage /></P>} />
        <Route path="/labor-rates" element={<P title="Labor Rates"><LaborRatesPage /></P>} />
        <Route path="/resource-summary" element={<P title="Resource Summary"><ResourceSummaryPage /></P>} />
        <Route path="/waste-factors" element={<P title="Waste Factors"><WasteFactorsPage /></P>} />
        <Route path="/cutting" element={<P title="Cutting Optimisation"><CuttingPage /></P>} />
        <Route path="/projects/:projectId/cutting" element={<P title="Cutting Optimisation"><CuttingPage /></P>} />
        <Route path="/norm-expansion" element={<P title="Production Norms"><NormExpansionPage /></P>} />

        <Route path="/assemblies" element={<P title="Assemblies"><AssembliesPage /></P>} />
        <Route path="/assemblies/library" element={<P title="Assembly Library"><AssemblyLibraryPage /></P>} />
        <Route path="/assemblies/new" element={<P title="New Assembly"><CreateAssemblyPage /></P>} />
        <Route path="/assemblies/:assemblyId" element={<P title="Assembly Editor"><AssemblyEditorPage /></P>} />

        <Route path="/validation" element={<P title="Validation"><ValidationPage /></P>} />
        <Route path="/compliance/builder" element={<P title="Compliance Rule Builder"><NlRuleBuilderPanel /></P>} />

        <Route path="/quantities" element={<P title="Quantity Takeoff"><QuantitiesPage /></P>} />
        <Route path="/takeoff" element={<P title="PDF Takeoff"><TakeoffPage /></P>} />
        {/* The PDF takeoff viewer's real home is the Measurements tab above,
            which mounts the same `modules/pdf-takeoff/TakeoffViewerModule` with
            the project's document library, the filmstrip and annotation
            deep-linking wired in. `/takeoff-viewer` used to mount that
            component a second time with no props at all — a poorer copy of the
            page next door that nothing in the app linked to. The route stays as
            a redirect so old bookmarks land somewhere, and it lives here rather
            than in the module manifest because `ModuleRoutes` mounts manifest
            routes only while the module is enabled, which would 404 the
            bookmark of anyone who had switched pdf-takeoff off. Same shape as
            the retired `/risk-analysis` below. */}
        <Route path="/takeoff-viewer" element={<Navigate to="/takeoff?tab=measurements" replace />} />
        <Route path="/dwg-takeoff" element={<P title="DWG Takeoff"><DwgTakeoffPage /></P>} />

        <Route path="/schedule" element={<P title="4D Schedule"><SchedulePage /></P>} />
        <Route path="/schedule/:id/cpm" element={<P title="CPM"><CPMViewRoute /></P>} />

        <Route path="/5d" element={<P title="5D Cost Model"><CostModelPage /></P>} />
        <Route path="/cost-control" element={<P title="Cost control"><CostControlPage /></P>} />

        <Route path="/analytics" element={<P title="Analytics"><AnalyticsPage /></P>} />

        <Route path="/inbox" element={<P title="Inbox"><InboxPage /></P>} />
        <Route path="/timeline" element={<P title="Timeline"><TimelinePage /></P>} />
        <Route path="/dashboards" element={<P title="Dashboards"><SnapshotsPage /></P>} />
        <Route path="/projects/:projectId/dashboards" element={<P title="Dashboards"><SnapshotsPage /></P>} />

        <Route path="/reports" element={<P title="Reports"><ReportsPage /></P>} />
        <Route path="/reporting" element={<P title="Reporting Dashboards"><ReportingPage /></P>} />

        {/* v10.6.0 modules */}
        <Route path="/projects/:projectId/prefab" element={<P title="Off-site / Prefab"><PrefabPage /></P>} />
        <Route path="/prefab" element={<P title="Off-site / Prefab"><PrefabPage /></P>} />
        <Route path="/projects/:projectId/cvr" element={<P title="Cost-Value Reconciliation"><CvrPage /></P>} />
        <Route path="/cvr" element={<P title="Cost-Value Reconciliation"><CvrPage /></P>} />
        <Route path="/projects/:projectId/site-logistics" element={<P title="Site Logistics"><SiteLogisticsPage /></P>} />
        <Route path="/site-logistics" element={<P title="Site Logistics"><SiteLogisticsPage /></P>} />
        <Route path="/commissioning" element={<P title="Commissioning"><CommissioningPage /></P>} />
        <Route path="/esg" element={<P title="ESG Site Performance"><EsgPage /></P>} />
        <Route path="/product-specs" element={<P title="Product specs"><ProductSpecsPage /></P>} />
        <Route path="/product-specs/:specId" element={<P title="Product specs"><ProductSpecsPage /></P>} />
        <Route path="/forms" element={<P title="Forms & checklists"><FormsPage /></P>} />

        <Route path="/funding" element={<P title="Public Funding"><FundingPage /></P>} />
        <Route path="/tenders" element={<P title="Tenders"><TendersPage /></P>} />
        <Route path="/projects/:projectId/tenders" element={<P title="Tenders"><TendersPage /></P>} />
        <Route path="/tenders/workspace" element={<P title="Requests from the BOQ"><RequestWorkspacePage /></P>} />
        <Route path="/projects/:projectId/tenders/workspace" element={<P title="Requests from the BOQ"><RequestWorkspacePage /></P>} />
        <Route path="/tenders/edit/tendering" element={<P title="Tendering"><TenderingPage /></P>} />
        <Route path="/tenders/edit/rfq" element={<P title="RFQ Bidding"><RFQBiddingPage /></P>} />
        <Route path="/projects/:projectId/tenders/edit/rfq" element={<P title="RFQ Bidding"><RFQBiddingPage /></P>} />
        <Route path="/tenders/new" element={<Navigate to="/tenders/edit/tendering?new=1" replace />} />
        <Route path="/tenders/:tenderId" element={<P title="Tenders"><TenderCardPage /></P>} />
        <Route path="/tenders/:tenderId/edit" element={<P title="Tenders"><TenderEditRedirect /></P>} />
        <Route path="/tendering" element={<P title="Tenders"><LegacyTenderRedirect source="tendering" /></P>} />
        <Route path="/tendering/:tenderId/bid-day" element={<P title="Bid day"><BidDayPage /></P>} />
        <Route path="/tendering/:tenderId/bid-no-bid" element={<P title="Bid / no-bid"><BidNoBidPage /></P>} />

        <Route path="/changeorders" element={<P title="Change Orders"><ChangeOrdersPage /></P>} />
        <Route path="/documents" element={<Navigate to="/files" replace />} />
        <Route path="/photos" element={<P title="Project Photos"><PhotosPage /></P>} />
        <Route path="/photos/compare/:compareId" element={<P title="Before and after"><PhotoComparePage /></P>} />
        <Route path="/photos/walks/:walkId" element={<P title="Site walk"><SiteWalkPage /></P>} />
        <Route path="/files/trash" element={<P title="Recycle Bin"><TrashPage /></P>} />
        <Route path="/files/search" element={<P title="Search across projects"><GlobalSearchPage /></P>} />
        <Route path="/files/transmittals" element={<P title="Transmittals"><TransmittalLogPage /></P>} />
        <Route path="/files/approvals" element={<P title="Approvals register"><FileApprovalsRegisterPage /></P>} />
        <Route path="/files" element={<P title="Documents"><FileManagerPage /></P>} />
        <Route path="/projects/:projectId/files" element={<P title="Documents"><FileManagerPage /></P>} />
        {/* Drawing-sheet index. The page takes :projectId when it is there
            and otherwise falls back to the active project, so both entries
            work and the sidebar can link the bare path. */}
        <Route path="/sheets" element={<P title="Drawing Sheets"><SheetsIndexPage /></P>} />
        <Route path="/projects/:projectId/sheets" element={<P title="Drawing Sheets"><SheetsIndexPage /></P>} />

        <Route path="/risks" element={<P title="Risk Register"><RiskRegisterPage /></P>} />
        {/* Monte Carlo IA merge (#71): the standalone Risk Analysis tool
            duplicated simulation that already lives in the Risk Register's
            Monte Carlo tab (register-driven) and the 5D Cost Model
            (BOQ-cost-driven). Collapse the third entry point into the Risk
            Register tab so there is one way in; old deep links still resolve. */}
        <Route path="/risk-analysis" element={<Navigate to="/risks?tab=montecarlo" replace />} />

        {/* Requirements merged into BIM Rules page, as its Requirements tab
            (the page drops the tab when oe_requirements is off). */}
        <Route path="/requirements" element={<Navigate to="/bim/rules?tab=requirements" replace />} />
        <Route
          path="/requirements/matrix"
          element={<P title="EIR Matrix"><RequirementsMatrixPage /></P>}
        />
        <Route path="/requirement-spec" element={<P title="Requirement specification"><RequirementSpecPage /></P>} />
        <Route path="/projects/:projectId/requirement-spec" element={<P title="Requirement specification"><RequirementSpecPage /></P>} />

        <Route path="/markups" element={<P title="Markups"><MarkupsPage /></P>} />
        <Route path="/markups/compare" element={<P title="Compare Revisions"><PdfComparePage /></P>} />
        <Route path="/punchlist" element={<P title="Punch List"><PunchListPage /></P>} />
        <Route path="/deadlines" element={<P title="Deadlines"><DeadlinesPage /></P>} />
        <Route path="/issues" element={<P title="Issues"><IssuesHubPage /></P>} />
        <Route path="/closeout" element={<P title="Handover & Closeout"><CloseoutPage /></P>} />
        <Route path="/field-reports" element={<P title="Field Reports"><FieldReportsPage /></P>} />

        <Route path="/finance" element={<P title="Finance"><FinancePage /></P>} />
        <Route path="/projects/:projectId/finance" element={<P title="Finance"><FinancePage /></P>} />

        <Route path="/procurement" element={<P title="Procurement"><ProcurementPage /></P>} />
        <Route path="/projects/:projectId/procurement" element={<P title="Procurement"><ProcurementPage /></P>} />

        <Route path="/safety" element={<P title="Safety"><SafetyPage /></P>} />
        <Route path="/projects/:projectId/safety" element={<P title="Safety"><SafetyPage /></P>} />

        <Route path="/credentials" element={<P title="Credentials"><CredentialsPage /></P>} />
        <Route path="/projects/:projectId/credentials" element={<P title="Credentials"><CredentialsPage /></P>} />
        <Route path="/projects/:projectId/permits" element={<P title="Permits"><PermitsPage /></P>} />
        <Route path="/projects/:projectId/staffing" element={<P title="Staffing"><ProjectStaffingPage /></P>} />
        <Route path="/projects/:projectId/staffing/files/:fileId" element={<P title="Staffing"><ProjectStaffingPage /></P>} />
        <Route path="/projects/:projectId/engineering-brief" element={<P title="Engineering brief"><EngineeringBriefPage /></P>} />
        <Route path="/projects/:projectId/handbook" element={<P title="Project handbook"><ProjectHandbookPage /></P>} />

        {/* The register of modules built here, and the screen each one renders
            on. `:moduleKey` is the module's key, not its URL: the loader owns
            the key-to-URL rule and the page asks the server for it. */}
        <Route path="/module-builder" element={<P title="Module Builder"><ModuleBuilderPage /></P>} />
        {/* Pages of modules installed from a ZIP, hosted in the shell (#540). */}
        <Route path="/modules/runtime/:moduleName" element={<P title="Module"><RuntimeModulePage /></P>} />
        <Route path="/modules/:moduleKey" element={<P title="Module"><GeneratedModulePage /></P>} />
        <Route path="/projects/:projectId/modules/:moduleKey" element={<P title="Module"><GeneratedModulePage /></P>} />

        <Route path="/contacts" element={<P title="Contacts"><ContactsPage /></P>} />
        <Route path="/projects/:projectId/tasks" element={<P title="Tasks"><TasksPage /></P>} />
        <Route path="/tasks" element={<P title="Tasks"><TasksPage /></P>} />
        <Route path="/projects/:projectId/rfi" element={<P title="RFI"><RFIPage /></P>} />
        <Route path="/rfi" element={<P title="RFI"><RFIPage /></P>} />
        <Route path="/rfi/:rfiId" element={<P title="RFI"><RFIDetailPage /></P>} />
        <Route path="/projects/:projectId/submittals" element={<P title="Submittals"><SubmittalsPage /></P>} />
        <Route path="/submittals" element={<P title="Submittals"><SubmittalsPage /></P>} />
        <Route path="/projects/:projectId/correspondence" element={<P title="Correspondence"><CorrespondencePage /></P>} />
        <Route path="/correspondence" element={<P title="Correspondence"><CorrespondencePage /></P>} />
        <Route path="/projects/:projectId/authority-submissions" element={<P title="Authority Submissions"><AuthoritySubmissionPage /></P>} />
        <Route path="/authority-submissions" element={<P title="Authority Submissions"><AuthoritySubmissionPage /></P>} />
        <Route path="/projects/:projectId/review-authority" element={<P title="Review Authority"><ReviewAuthorityPage /></P>} />
        <Route path="/review-authority" element={<P title="Review Authority"><ReviewAuthorityPage /></P>} />
        <Route path="/projects/:projectId/signing" element={<P title="E-Signatures"><SigningPage /></P>} />
        <Route path="/signing" element={<P title="E-Signatures"><SigningPage /></P>} />
        <Route path="/projects/:projectId/source-data" element={<P title="Source Data"><SourceDataPage /></P>} />
        <Route path="/source-data" element={<P title="Source Data"><SourceDataPage /></P>} />
        <Route path="/projects/:projectId/project-route" element={<P title="Route Classifier"><ProjectRoutePage /></P>} />
        <Route path="/project-route" element={<P title="Route Classifier"><ProjectRoutePage /></P>} />
        <Route path="/projects/:projectId/site-supervision" element={<P title="Site Supervision"><SiteSupervisionPage /></P>} />
        <Route path="/site-supervision" element={<P title="Site Supervision"><SiteSupervisionPage /></P>} />
        <Route path="/site-notices" element={<P title="Site Notices"><SiteNoticesPage /></P>} />
        <Route path="/site-notices/:noticeId" element={<P title="Site Notices"><SiteNoticesPage /></P>} />
        <Route path="/projects/:projectId/commitments" element={<P title="Commitments and releases"><CommitmentReleasePage /></P>} />
        <Route path="/projects/:projectId/economics" element={<P title="Economics"><EconomicsPage /></P>} />
        <Route path="/projects/:projectId/delivery" element={<P title="Delivery model"><DeliveryModelPage /></P>} />
        <Route path="/projects/:projectId/plant-register" element={<P title="Plant register"><PlantRegisterPage /></P>} />
        <Route path="/projects/:projectId/procurement-concept" element={<P title="Procurement concept"><ProcurementConceptPage /></P>} />
        <Route path="/projects/:projectId/stakeholders" element={<P title="Stakeholders"><StakeholdersPage /></P>} />
        <Route path="/projects/:projectId/stakeholders/:section" element={<P title="Stakeholders"><StakeholdersPage /></P>} />
        <Route path="/projects/:projectId/governance" element={<P title="Project governance"><ProjectGovernancePage /></P>} />
        <Route path="/projects/:projectId/cde" element={<P title="CDE"><CDEPage /></P>} />
        <Route path="/cde" element={<P title="CDE"><CDEPage /></P>} />
        <Route path="/projects/:projectId/transmittals" element={<P title="Transmittals"><TransmittalsPage /></P>} />
        <Route path="/transmittals" element={<P title="Transmittals"><TransmittalsPage /></P>} />
        <Route path="/projects/:projectId/design" element={<P title="Design management"><DesignManagementPage /></P>} />
        <Route path="/projects/:projectId/meetings" element={<P title="Meetings"><MeetingsPage /></P>} />
        <Route path="/meetings" element={<P title="Meetings"><MeetingsPage /></P>} />
        <Route path="/projects/:projectId/inspections" element={<P title="Inspections"><InspectionsPage /></P>} />
        <Route path="/inspections" element={<P title="Inspections"><InspectionsPage /></P>} />
        <Route path="/projects/:projectId/ncr" element={<P title="NCR"><NCRPage /></P>} />
        <Route path="/ncr" element={<P title="NCR"><NCRPage /></P>} />
        <Route path="/projects/:projectId/postcalc" element={<P title="Post-calculation"><PostCalcPage /></P>} />
        <Route path="/postcalc" element={<P title="Post-calculation"><PostCalcPage /></P>} />
        <Route path="/projects/:projectId/site-inventory" element={<P title="Site Inventory"><SiteInventoryPage /></P>} />
        <Route path="/site-inventory" element={<P title="Site Inventory"><SiteInventoryPage /></P>} />
        <Route path="/projects/:projectId/site-prep" element={<P title="Site Mobilisation"><SitePrepPage /></P>} />
        <Route path="/site-prep" element={<P title="Site Mobilisation"><SitePrepPage /></P>} />
        <Route path="/projects/:projectId/temporary-works" element={<P title="Temporary Works"><TemporaryWorksPage /></P>} />
        <Route path="/temporary-works" element={<P title="Temporary Works"><TemporaryWorksPage /></P>} />
        <Route path="/projects/:projectId/interface-management" element={<P title="Interface Register"><InterfaceManagementPage /></P>} />
        <Route path="/interface-management" element={<P title="Interface Register"><InterfaceManagementPage /></P>} />
        <Route path="/projects/:projectId/defects-liability" element={<P title="Defects Liability"><DefectsLiabilityPage /></P>} />
        <Route path="/defects-liability" element={<P title="Defects Liability"><DefectsLiabilityPage /></P>} />
        <Route path="/projects/:projectId/guarantees" element={<P title="Guarantees"><GuaranteesPage /></P>} />
        <Route path="/projects/:projectId/quotes" element={<P title="Quote capture"><QuoteCapturePage /></P>} />
        <Route path="/quotes" element={<P title="Quote capture"><QuoteCapturePage /></P>} />
        <Route path="/projects/:projectId/guarantees/:guaranteeId" element={<P title="Guarantee"><GuaranteeDetailPage /></P>} />
        <Route path="/portfolio/guarantees/register" element={<P title="Guarantees"><GuaranteesPage /></P>} />
        <Route path="/portfolio/guarantees" element={<P title="Guarantee exposure"><GuaranteesExposurePage /></P>} />
        <Route path="/condition" element={<P title="Condition & Maintenance Plan"><ConditionPage /></P>} />
        <Route path="/accounting-sync" element={<P title="Accounting sync"><AccountingSyncPage /></P>} />
        <Route path="/accounting-sync/oauth/callback" element={<P title="Accounting sync"><AccountingSyncOAuthCallbackPage /></P>} />
        <Route path="/projects/:projectId/moc" element={<P title="Management of Change"><MoCPage /></P>} />
        <Route path="/moc" element={<P title="Management of Change"><MoCPage /></P>} />
        {/* Construction Control (QA/QC) - acceptance criteria, inspections,
            material passports, as-built records, hold points, handover. */}
        <Route path="/construction-control" element={<P title="Construction Control"><ConstructionControlPage /></P>} />
        <Route path="/projects/:projectId/construction-control" element={<P title="Construction Control"><ConstructionControlPage /></P>} />
        {/* Portfolio / multi-project (schedule-of-schedules) - cross-project,
            so it is NOT scoped to the active project. Note: /portfolio/capacity
            and /portfolio/leveling are distinct resource-planning surfaces. */}
        <Route path="/portfolio" element={<P title="Portfolio"><PortfolioPage /></P>} />
        <Route path="/capital-plan" element={<P title="Capital plan"><CapitalPlanPage /></P>} />
        <Route path="/portfolio/wip" element={<P title="WIP report"><WipReportPage /></P>} />
        <Route path="/projects/:projectId/wip" element={<P title="WIP report"><ProjectWipPage /></P>} />

        <Route path="/users" element={<P title="User Management"><UserManagementPage /></P>} />
        {/* Teams sit beside Users rather than under Governance: they are
            per-project and edited by the project owner, not deployment-wide
            policy set by an administrator. */}
        <Route path="/teams" element={<P title="Teams and Visibility"><TeamsPage /></P>} />
        <Route
          path="/admin/audit-log"
          element={
            <AdminOnly redirectTo="/settings">
              <P title="Audit Log"><AuditLogPage /></P>
            </AdminOnly>
          }
        />
        {/* Governance — merged home for Permissions, Approval Routes and
            Validation Rules (three /modules-style top tabs). The active
            tab is driven by ?tab=permissions|approvals|validation. */}
        <Route path="/governance" element={<P title="Governance"><GovernancePage /></P>} />
        {/* The three standalone pages now live as Governance tabs (mounted
            inside GovernancePage). Redirect old links — and any internal
            navigations — to the matching tab so nothing breaks. */}
        <Route path="/admin/permissions" element={<Navigate to="/governance?tab=permissions" replace />} />
        <Route path="/admin/webhook-targets" element={<P title="Webhook Targets"><WebhookTargetsPage /></P>} />
        <Route path="/admin/validation-rules" element={<Navigate to="/governance?tab=validation" replace />} />
        <Route path="/approval-routes" element={<Navigate to="/governance?tab=approvals" replace />} />
        {/* Legacy redirect — moved 2026-05-23 from PropDev settings; now to Governance. */}
        <Route path="/property-dev/settings/validation-rules" element={<Navigate to="/governance?tab=validation" replace />} />
        <Route path="/modules" element={<P title="Modules"><ModulesPage /></P>} />
        <Route path="/modules/developer-guide" element={<P title="Module Developer Guide"><ModuleDeveloperGuide /></P>} />

        <Route path="/setup/databases" element={<P title="Databases & Resources"><DatabaseSetupPage /></P>} />
        <Route path="/settings" element={<P title="Settings"><SettingsPage /></P>} />
        <Route path="/integrations" element={<P title="Integrations"><IntegrationsPage /></P>} />
        <Route path="/jobs" element={<P title="Background Jobs"><JobsPage /></P>} />
        <Route path="/workflows" element={<P title="Approval Workflows"><WorkflowsPage /></P>} />
        <Route path="/projects/:projectId/workflows" element={<P title="Approval Workflows"><WorkflowsPage /></P>} />
        <Route path="/rebar-schedule" element={<P title="Rebar Schedule"><RebarSchedulePage /></P>} />
        <Route path="/projects/:projectId/rebar-schedule" element={<P title="Rebar Schedule"><RebarSchedulePage /></P>} />
        <Route path="/rebar-schedule/member" element={<P title="Rebar Schedule"><RebarMemberPage /></P>} />
        <Route path="/projects/:projectId/rebar-schedule/member" element={<P title="Rebar Schedule"><RebarMemberPage /></P>} />
        <Route path="/rfq-bidding" element={<P title="Tenders"><LegacyTenderRedirect source="rfq_bidding" /></P>} />
        <Route path="/projects/:projectId/rfq-bidding" element={<P title="Tenders"><LegacyTenderRedirect source="rfq_bidding" /></P>} />
        <Route path="/saved-views" element={<P title="Saved Views"><SavedViewsPage /></P>} />
        <Route path="/projects/:projectId/saved-views" element={<P title="Saved Views"><SavedViewsPage /></P>} />
        <Route path="/about" element={<P title="About"><AboutPage /></P>} />
        <Route path="/about/ai" element={<P title="AI in this product"><AiTransparencyPage /></P>} />
        <Route path="/how-it-works" element={<P title="How it works"><HowItWorksPage /></P>} />
        {/* Cases (playbooks) - list at /cases, the stepper at /cases/:playbookId
            (one component serves both so it stays a single lazy chunk).
            The editor is a separate chunk: most readers never author a case,
            and the form has no business loading for the ones who do not.
            /cases/new is declared before the stepper for readability only -
            the router ranks a static segment above a dynamic one regardless. */}
        <Route path="/videos" element={<P title="Videos"><VideosPage /></P>} />
        <Route path="/courses" element={<P title="Courses and guides"><CoursesPage /></P>} />
        <Route path="/packs" element={<P title="Packs"><PacksPage /></P>} />
        <Route path="/packs/focus" element={<P title="Packs"><PackFocusPage /></P>} />
        <Route path="/packs/:slug" element={<P title="Packs"><PackDetailPage /></P>} />
        <Route path="/onboarding/demo" element={<P title="Demo projects"><DemoChooserPage /></P>} />
        <Route path="/cases" element={<P title="Cases"><CasesPage /></P>} />
        <Route path="/cases/new" element={<P title="Cases"><CaseEditorPage /></P>} />
        <Route path="/cases/:playbookId/edit" element={<P title="Cases"><CaseEditorPage /></P>} />
        <Route path="/cases/:playbookId" element={<P title="Cases"><CasesPage /></P>} />
        {/* Inside track - backers-only early-look panel (donation perk):
            recent releases (reused from the /about changelog) + a short
            coming-next list. Gated client-side by a supporter access code
            remembered in localStorage; never gates the AGPL code itself. */}
        <Route path="/inside" element={<P title="Inside track"><InsidePage /></P>} />
        <Route path="/project-intelligence" element={<P title="Project Intelligence"><ProjectIntelligencePage /></P>} />
        {/* Data paths: the user-facing data map; /architecture stays the developer view. */}
        <Route path="/data-paths" element={<P title="Data paths"><DataPathsPage /></P>} />
        <Route path="/data-paths/:module" element={<P title="Data paths"><DataPathsPage /></P>} />
        {/* Architecture Map — internal tool, admin-only. Surfaces module
            dependency graph + DDC integrity audit; not for day-to-day use. */}
        <Route
          path="/architecture"
          element={
            <AdminOnly>
              <P title="Architecture Map"><ArchitectureMapPage /></P>
            </AdminOnly>
          }
        />

        {/* EAC v2 (RFC 35) — block editor primitives preview, dev-only.
            Both the demo page and the orphan block-editor route are
            gated to admins so a regular customer can't stumble into the
            unfinished editor by URL. */}
        <Route
          path="/eac/demo"
          element={
            <AdminOnly>
              <P title="EAC Block Primitives"><EacDemoPage /></P>
            </AdminOnly>
          }
        />
        <Route
          path="/eac/blocks/:eacId"
          element={
            <AdminOnly>
              <P title="EAC Block Editor"><EACBlockEditorPage /></P>
            </AdminOnly>
          }
        />

        {/* Styles Lab — design exploration, internal; admin-only so the
            design system playground doesn't bleed into the customer UX. */}
        <Route
          path="/styles-lab"
          element={
            <AdminOnly>
              <P title="Styles Lab"><StylesLabPage /></P>
            </AdminOnly>
          }
        />

        {/* 18-Modules Wave — Field Operations */}
        <Route path="/service" element={<P title="Service & Maintenance"><ServicePage /></P>} />
        <Route path="/projects/:projectId/service" element={<P title="Service & Maintenance"><ServicePage /></P>} />
        <Route path="/equipment" element={<P title="Equipment & Fleet"><EquipmentPage /></P>} />
        <Route path="/dispatch" element={<P title="Dispatch board"><DispatchPage /></P>} />
        <Route path="/haul-tickets" element={<P title="Haul tickets"><HaulTicketsPage /></P>} />
        {/* The fleet is a company register, not a project one: only a hire
            (EquipmentRental) carries a project, the machine itself does not.
            A route with :projectId in it promised a filter the data cannot
            express, and the page answered it with the whole register, silently.
            Redirected rather than deleted so an old link still lands somewhere
            true. Same for the two registers below. */}
        <Route path="/projects/:projectId/equipment" element={<Navigate to="/equipment" replace />} />
        <Route path="/payroll" element={<P title="Payroll"><PayrollPage /></P>} />
        <Route path="/cost-benchmarks" element={<P title="Past project benchmarks"><CostBenchmarksPage /></P>} />
        <Route path="/projects/:projectId/payroll" element={<P title="Payroll"><PayrollPage /></P>} />
        <Route path="/certified-payroll" element={<P title="Certified Payroll"><CertifiedPayrollPage /></P>} />
        <Route path="/projects/:projectId/certified-payroll" element={<P title="Certified Payroll"><CertifiedPayrollPage /></P>} />
        <Route path="/daily-diary" element={<P title="Daily Diary"><DailyDiaryPage /></P>} />
        <Route path="/projects/:projectId/daily-diary" element={<P title="Daily Diary"><DailyDiaryPage /></P>} />
        <Route path="/field-time" element={<P title="Field Time"><FieldTimePage /></P>} />
        <Route path="/site-sensors" element={<P title="Site Sensors"><SiteSensorsPage /></P>} />
        <Route path="/projects/:projectId/site-sensors" element={<P title="Site Sensors"><SiteSensorsPage /></P>} />
        <Route path="/projects/:projectId/field-time" element={<P title="Field Time"><FieldTimePage /></P>} />
        <Route path="/portal" element={<P title="Client & Partner Portal"><PortalPage /></P>} />
        {/* Portal users, access rules and sessions carry no project at all. */}
        <Route path="/projects/:projectId/portal" element={<Navigate to="/portal" replace />} />
        <Route path="/resources" element={<P title="Resources & Crew"><ResourcesPage /></P>} />
        <Route path="/projects/:projectId/resources" element={<P title="Resources & Crew"><ResourcesPage /></P>} />
        <Route path="/portfolio/capacity" element={<P title="Capacity Planning"><CapacityPlanningPage /></P>} />
        <Route path="/portfolio/leveling" element={<P title="Resource Leveling"><ResourceLevelingPage /></P>} />

        {/* 18-Modules Wave — Commercial */}
        <Route path="/contracts" element={<P title="Contracts"><ContractsPage /></P>} />
        <Route path="/framework-agreements" element={<P title="Framework Agreements"><FrameworkRegisterPage /></P>} />
        <Route path="/framework-agreements/:id" element={<P title="Framework Agreements"><FrameworkAgreementPage /></P>} />
        <Route path="/central-purchasing" element={<P title="Central Purchasing"><CentralPurchasingPage /></P>} />
        <Route path="/central-purchasing/:id" element={<P title="Central Purchasing"><CentralPurchasingBundlePage /></P>} />
        <Route path="/payment-clock" element={<P title="Payment Clock"><PaymentClockPage /></P>} />
        <Route path="/tax-withholding" element={<P title="Withholding Tax"><TaxWithholdingPage /></P>} />
        <Route path="/china-tax" element={<P title="China VAT"><ChinaTaxPage /></P>} />
        <Route path="/tax-rates" element={<P title="Tax Rates"><TaxRatesPage /></P>} />
        <Route path="/local-charges" element={<P title="Local charges"><LocalChargesPage /></P>} />
        <Route path="/admin/legal-entities" element={<P title="Legal Entities"><LegalEntitiesPage /></P>} />
        <Route path="/einvoice-clearance" element={<P title="E-invoice Clearance"><EInvoiceClearancePage /></P>} />
        <Route path="/cost-match" element={<P title="Cost Match"><CostMatchPage /></P>} />
        <Route path="/full-evm" element={<P title="Earned Value"><FullEvmPage /></P>} />
        <Route path="/fx" element={<P title="Currencies"><FxPage /></P>} />
        <Route path="/projects/:projectId/contracts" element={<P title="Contracts"><ContractsPage /></P>} />
        <Route path="/projects/:projectId/framework-agreements" element={<P title="Framework Agreements"><FrameworkRegisterPage /></P>} />
        <Route path="/projects/:projectId/contracts/claims/:claimId" element={<P title="Progress Claim"><ProgressClaimDetailPage /></P>} />
        <Route path="/subcontractors" element={<P title="Subcontractors"><SubcontractorsPage /></P>} />
        {/* A subcontractor is a company relationship; only the agreement
            (SubcontractAgreement) is struck against a project. */}
        <Route path="/projects/:projectId/subcontractors" element={<Navigate to="/subcontractors" replace />} />
        <Route path="/bid-management" element={<P title="Bid Management"><BidManagementPage /></P>} />
        <Route path="/projects/:projectId/bid-management" element={<P title="Bid Management"><BidManagementPage /></P>} />
        <Route path="/crm" element={<P title="CRM"><CRMPage /></P>} />
        <Route path="/win-loss" element={<P title="Bid outcomes"><WinLossPage /></P>} />
        <Route path="/tendering/solicitations" element={<P title="Solicitations"><SolicitationsPage /></P>} />
        <Route path="/norms-registry" element={<P title="Codes & Norms"><NormsRegistryPage /></P>} />
        <Route path="/property-dev" element={<P title="Property Development"><PropertyDevPage /></P>} />
        <Route path="/property-dev/developments/:devId/geo" element={<P title="Development map"><DevelopmentGeoPage /></P>} />
        <Route path="/property-dev/developments/:devId/pricing" element={<P title="Pricing Engine"><PropertyDevPricingEnginePage /></P>} />
        <Route path="/property-dev/developments/:devId/inventory-map" element={<P title="Inventory Map"><PropertyDevInventoryMapPage /></P>} />
        <Route path="/property-dev/developments/:devId/compliance" element={<P title="Compliance dashboard"><PropertyDevCompliancePage /></P>} />
        <Route path="/property-dev/admin/bulk-operations" element={<P title="Bulk Operations"><PropertyDevBulkOperationsPage /></P>} />
        <Route path="/property-dev/dashboards" element={<P title="Property Development Dashboards"><PropertyDevDashboardsHub /></P>} />
        <Route
          path="/property-dev/settings/house-types"
          element={
            <P title="House Type Catalogue"><PropertyDevHouseTypeSettingsPage /></P>
          }
        />
        <Route
          path="/property-dev/settings/document-templates"
          element={
            <P title="Document Templates"><PropertyDevDocumentTemplatesSettingsPage /></P>
          }
        />
        <Route path="/property-dev/dashboards/:key" element={<P title="Property Development Dashboard"><PropertyDevDashboardFullView /></P>} />
        <Route path="/leasing" element={<P title="Leasing"><LeasingPage /></P>} />
        <Route path="/leasing/:leaseId" element={<P title="Leasing"><LeaseDetailPage /></P>} />
        <Route path="/measurement-book" element={<P title="Measurement book"><MeasurementBookPage /></P>} />
        <Route path="/service-charges" element={<P title="Service charges"><ServiceChargesPage /></P>} />
        <Route path="/service-charges/:associationId" element={<P title="Service charges"><ServiceChargesAssociationPage /></P>} />
        <Route path="/accommodation" element={<P title="Accommodation"><AccommodationListPage /></P>} />
        <Route path="/accommodation/calendar" element={<P title="Accommodation Calendar"><AccommodationCalendarPage /></P>} />
        <Route path="/accommodation/:id" element={<P title="Accommodation"><AccommodationDetailPage /></P>} />
        <Route path="/supplier-catalogs" element={<P title="Supplier Catalogs"><SupplierCatalogsPage /></P>} />

        {/* Geo Hub — Cesium 3D Tiles + cross-module geo. */}
        <Route path="/geo" element={<P title="Geo Hub"><GeoHubPage /></P>} />
        <Route path="/geo/admin" element={<P title="Geo Hub Admin"><GeoHubAdminPage /></P>} />
        <Route path="/geo-hub" element={<Navigate to="/geo" replace />} />
        <Route path="/geo-hub/admin" element={<Navigate to="/geo/admin" replace />} />
        <Route path="/projects/:projectId/geo" element={<P title="Project map"><ProjectGeoPage /></P>} />
        <Route path="/projects/:projectId/geo-hub" element={<Navigate to="/geo" replace />} />

        {/* 18-Modules Wave — Schedule & Quality */}
        <Route path="/schedule-advanced" element={<P title="Advanced Schedule"><ScheduleAdvancedPage /></P>} />
        <Route path="/projects/:projectId/schedule-advanced" element={<P title="Advanced Schedule"><ScheduleAdvancedPage /></P>} />
        <Route path="/takt" element={<P title="Takt Planning"><TaktSchedulePage /></P>} />
        <Route path="/projects/:projectId/takt" element={<P title="Takt Planning"><TaktSchedulePage /></P>} />
        <Route path="/qms" element={<P title="Quality Management"><QMSPage /></P>} />
        <Route path="/projects/:projectId/qms" element={<P title="Quality Management"><QMSPage /></P>} />
        <Route path="/hse-advanced" element={<P title="HSE Management"><HSEAdvancedPage /></P>} />
        <Route path="/projects/:projectId/hse-advanced" element={<P title="HSE Management"><HSEAdvancedPage /></P>} />
        <Route path="/carbon" element={<P title="Carbon & ESG"><CarbonPage /></P>} />
        <Route path="/projects/:projectId/carbon" element={<P title="Carbon & ESG"><CarbonPage /></P>} />
        <Route path="/bi-dashboards" element={<P title="BI Dashboards"><BIDashboardsPage /></P>} />
        <Route path="/projects/:projectId/bi-dashboards" element={<P title="BI Dashboards"><BIDashboardsPage /></P>} />
        <Route path="/project-controls" element={<P title="Project Controls"><ProjectControlsPage /></P>} />
        <Route path="/projects/:projectId/project-controls" element={<P title="Project Controls"><ProjectControlsPage /></P>} />

        {/* Convenience route aliases — redirect to canonical paths */}
        {/* `/dashboard` renders DashboardPage directly. The earlier alias
            redirected to `/`, but BUG-215 made `/` redirect authed users to
            `/projects`, leaving DashboardPage unreachable. */}
        <Route path="/dashboard" element={<P title="Dashboard"><DashboardPage /></P>} />
        <Route path="/change-orders" element={<Navigate to="/changeorders" replace />} />
        <Route path="/punch-list" element={<Navigate to="/punchlist" replace />} />
        {/* Variations (FIDIC/JCT VOs) — distinct from generic change-orders;
            its own register tracks contractual variation instructions with
            day-works, instructions, time-impact analysis. */}
        <Route path="/variations" element={<P title="Variations"><VariationsPage /></P>} />
        <Route path="/estimate-archive" element={<P title="Sealed estimates"><EstimateArchivePage /></P>} />
        <Route path="/estimate-archive/:sealId" element={<P title="Sealed estimate"><SealPage /></P>} />
        <Route path="/projects/:projectId/variations" element={<P title="Variations"><VariationsPage /></P>} />
        <Route path="/change-intelligence" element={<P title="Change Intelligence"><ChangeIntelligencePage /></P>} />
        <Route path="/projects/:projectId/change-intelligence" element={<P title="Change Intelligence"><ChangeIntelligencePage /></P>} />
        <Route path="/claims-evidence" element={<P title="Claims Evidence"><ClaimsEvidencePage /></P>} />
        <Route path="/projects/:projectId/claims-evidence" element={<P title="Claims Evidence"><ClaimsEvidencePage /></P>} />
        <Route path="/value" element={<P title="Value Realized"><ValueDashboardPage /></P>} />
        <Route path="/projects/:projectId/value" element={<P title="Value Realized"><ValueDashboardPage /></P>} />
        <Route path="/phone-log" element={<P title="Phone Log"><PhoneLogPage /></P>} />
        <Route path="/projects/:projectId/phone-log" element={<P title="Phone Log"><PhoneLogPage /></P>} />
        <Route path="/connectors" element={<P title="Document Connectors"><ConnectorsPage /></P>} />
        <Route path="/projects/:projectId/connectors" element={<P title="Document Connectors"><ConnectorsPage /></P>} />
        <Route path="/reconciliation" element={<P title="Event Reconciliation"><ReconciliationPage /></P>} />
        <Route path="/projects/:projectId/reconciliation" element={<P title="Event Reconciliation"><ReconciliationPage /></P>} />
        {/* Inbound Capture admin view - reads captured email / chat messages and
            the configured sources. Admin-only (the read endpoint also gates with
            inbound.read; the page exposes no secrets, only what was captured). */}
        <Route
          path="/inbound"
          element={
            <AdminOnly>
              <P title="Inbound Capture"><InboundCapturePage /></P>
            </AdminOnly>
          }
        />
        <Route
          path="/projects/:projectId/inbound"
          element={
            <AdminOnly>
              <P title="Inbound Capture"><InboundCapturePage /></P>
            </AdminOnly>
          }
        />
        {/* The file-import sibling of the capture gateway above: it reads one
            exported message and keeps nothing, so it needs neither the admin
            gate nor a project in context. */}
        <Route path="/inbound-email" element={<P title="Email Delay Scan"><InboundEmailPage /></P>} />
        <Route path="/find" element={<P title="Find Records"><RetrievalPage /></P>} />
        <Route path="/projects/:projectId/find" element={<P title="Find Records"><RetrievalPage /></P>} />
        <Route path="/estimates" element={<Navigate to="/boq" replace />} />
        <Route path="/profile" element={<Navigate to="/settings" replace />} />
        <Route path="/notifications" element={<P title="Notifications"><NotificationsPage /></P>} />

        {/* Plugin module routes — lazy-loaded */}
        {moduleRoutes}

        {/* 404 — catch-all for unknown routes */}
        <Route path="*" element={isAuthenticated ? <P title="Not Found"><NotFoundPage /></P> : <Navigate to="/login" replace />} />
        </Route>
      </Routes>
      <ToastContainer />
      <GlobalTitleTooltip />
      {/* The public demonstration explaining that it will not keep a change,
          and offering the copy that would. Mounted once at the root because
          the refusal can arrive from any screen; renders nothing until the
          server has actually refused a write, so an installed deployment
          never shows it. */}
      <DemoReadOnlyDialog />
      {/* Non-blocking progress for a ready-made pack that keeps provisioning
          (cost databases, modules, sample projects) in the background after the
          user has already entered the app from onboarding. Mounted at the root
          so it survives navigation; no-op until an install is in flight. */}
      <BackgroundInstallBanner />
      <FloatingQueuePanel />
      {/* Mobile PWA — Slice 1.  Single, discrete install nudge handled
          entirely inside <PWAInstallPrompt /> (cooldown, iOS branch,
          standalone-mode detection).  Safe to mount unauthenticated:
          on login screen the user may also want to install the app. */}
      <PWAInstallPrompt />
      {/* DDC-CWICR-OE */}
      <span aria-hidden="true" style={{ position: 'absolute', width: 0, height: 0, overflow: 'hidden' }}>
        {'\u200B\u200C\u200D\u200B\u200C\u200D\u200B'}
        DataDrivenConstruction·CWICR·OpenConstructionERP·2026
      </span>
    </Suspense>
  );
}
