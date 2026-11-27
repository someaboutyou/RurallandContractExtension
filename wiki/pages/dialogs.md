---
kind: dialogs-index
---

# 对话框索引（frontend/src/components 全量 *Dialog.vue）

> 防复发约定：新增对话框组件时必须在本表登记一行（组件名 + 宿主 + 用途），
> `wiki-lint.py` 会检查"被引用但 wiki 未记载"的对话框。宿主由 import 关系核实。

## 调查域（调查结果对话框 ContractorResultDialog 内，入口：承包方管理页/地块总览页 → 行「编辑/查看详情」）

| 组件 | 用途 | 宿主 |
|---|---|---|
| ContractorResultDialog | 调查结果录入/查看主对话框，全部结构变更操作的唯一入口 | SurveyContractorView、ParcelOverviewView |
| SwapParcelsDialog | 地块互换（同村组两户交换地块，待保存制） | ContractorResultDialog |
| TransferParcelsDialog | 地块划转（划给同组另一户，待保存制） | ContractorResultDialog |
| SplitHouseholdDialog | 分户（原户注销拆出新户） | ContractorResultDialog |
| MergeHouseholdDialog | 合户（多户合并为新户） | ContractorResultDialog |
| DeregisterDialog | 注销承包方 | ContractorResultDialog |
| RemoveParcelDialog | 移除地块 | ContractorResultDialog |
| AttachmentPreviewDialog | 附件预览 | ContractorResultDialog、RequestView |

## 承包方 / 数据中心域

| 组件 | 用途 | 宿主 |
|---|---|---|
| ContractorBatchMaintainDialog | 批量维护承包方 | SurveyContractorView |
| ContractorExportDialog | 导出承包方资料 | SurveyContractorView |
| ContractorLockDialog | 锁定/解锁户 | SurveyContractorView |
| ContractorRelationDialog | 家庭关系处理 | SurveyContractorView |
| ContractorXlsImportDialog | 承包户清单导入（Excel） | SurveyContractorView |
| ContractorListExportDialog | 清单导出（数据中心） | ContractorView、DataExportView |
| ContractorListImportDialog | 承包户清单导入（Excel） | ContractorView、DataImportView |
| ContractorDialog | 编辑/新增承包方 | ContractorView |
| DbQualityCheckDialog | 数据质检（数据中心） | ContractorView、DataExportView、IssuerView |
| AttachOrphanDialog | 无主地块挂接到承包户 | ParcelOverviewView |

## 发包方 / 批次域

| 组件 | 用途 | 宿主 |
|---|---|---|
| IssuerAnnouncementDialog | 村组公告表 | IssuerView |
| IssuerBatchExportDialog | 导出发包方资料 | IssuerView |
| IssuerExportProgressDialog | 发包方导出任务进度 | IssuerView |
| IssuerXlsImportDialog | 导入发包方清单（Excel） | IssuerView、DataImportView |
| MergeIssuerDialog | 合并发包方 | IssuerView |
| BatchCreateDialog | 新建调查批次 | SurveyView |
| QualityCheckDialog | 数据质检（批次口径） | ContractorView、DataExportView、IssuerView、SurveyView |

## 地块 / GIS / 图层域

| 组件 | 用途 | 宿主 |
|---|---|---|
| AddParcelDialog | 新增地块属性信息 | ParcelOverviewView、ParcelInfoPanel |
| ParcelImportDialog | 导入承包地块数据 | ParcelOverviewView |
| ParcelInitializeDialog | 数据初始化 | ParcelOverviewView |
| ParcelVectorExportDialog | 导出矢量数据 | ParcelOverviewView |
| BoundaryMaintainDialog | 地块边界维护 | ParcelInfoPanel |
| PublishRasterDialog | 发布影像到底图 | LayerManagementView |

## 合同 / 申请 / 系统域

| 组件 | 用途 | 宿主 |
|---|---|---|
| HouseholdApplicationBatchDialog | 批量下载单户申请书 | ContractManagementView |
| SurveyContractBatchExportDialog | 批量导出延包合同 | ContractManagementView |
| SurveyContractGenerateDialog | 生成延包合同 | ContractManagementView、ContractInfoPanel |
| RequestEditDialog | 编辑/新增业务申请 | RequestView |
| LicenseDialog | 系统授权（机器码/激活） | App.vue |

## 死组件（无任何 import 引用，待清理，不要求 wiki 记载）

ChangeHeadDialog、ContractorXlsExportDialog、DeregisteredContractorsDialog、
MaintainMembersDialog、SplitParcelDialog、TaskAssignDialog、IssuerSurveyDialog
（IssuerSurveyDialog 仅在 surveyStatus.js 注释中提及，运行时无入口）。
