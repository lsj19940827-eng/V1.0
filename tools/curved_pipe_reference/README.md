# 原生曲管独立参考复核

本复核用于 `integrations/rhino8/testcases/native_curved_siphon.json`，只建立数量参考，不将当前相切曲管的原生布尔失败改为通过，也不属于桌面视觉验收。

冻结参考在 `integrations/rhino8/testcases/references/native_curved_siphon.reference.json`。当前回填参考为 **3140.4381133788556 m³**，其性质是独立数值收敛参考，尚无已证明的全局严格误差上界。`manifest.json` 保留 `UNSUPPORTED_NATIVE_TANGENCY`，运行器仍要求真实计算成功、有效闭合几何以及数量一致；没有预期失败豁免。

## 原公式为何需要修正

设开挖实体为 $E$，按冻结竖直断面直纹放样的垫层为 $M$，沿完整原生空间轴线扫掠的圆管外包为 $P$。本算例的管体和垫层均在开挖范围内，回填体积应按集合并集扣除：

$$
V_{\mathrm{backfill}}=V_E-V_M-V_P+V_{M\cap P}.
$$

旧参考省略了最后一项，并以 $\pi r^2L$ 表示管体体积。空间曲线扫掠与竖直断面直纹垫层并非处处相切，局部确有交叠，重复扣除会使回填偏小。

| 独立计算项目 | 体积（m³） |
| --- | ---: |
| 开挖，双线性直纹面散度积分 | 3430.078280994108 |
| 垫层，双线性直纹面散度积分 | 33.12370125044234 |
| 理想圆管解析体积 $\pi r^2L$ | 256.6564429691081 |
| 未经布尔的完整原生管体体积 | 256.6565691670471 |
| 管体与垫层交叠，细网格和每跨 128 次细分 | 0.14010280223758537 |
| 旧参考 | 3140.2981367745574 |
| 修正后，仍采用理想圆管体积 | 3140.438239576795 |
| 修正后，采用完整原生管体体积 | 3140.4381133788556 |

采用原生管体的最终参考比旧参考增加 **0.13997660429822645 m³**；这包括加回交叠，以及原生完整管体比理想圆管多出的 **0.0001261979389823864 m³**。

## 独立方法与误差范围

`ExtractPipe.cs` 只读取冻结轴线 3DM，按冻结外径独立调用 `Brep.CreatePipe` 构造完整管体，不调用生产 `NativeGeometry`，不读取生产布尔成果或生产工程量。完整管体另存为 `complete-pipe.3dm`，以原生体积积分取得完整管体体积。两套三角网格均检查有效、闭合、定向流形，最终网格 JSON 不包含生产差集。

`verify_curved_pipe_reference.py` 以独立的二维半空间裁切和解析积分求交。闭合定向三角面片在水平面投影后，其高度是一次函数；在每个垫层三角单元上，积分面片以上、但限于垫层厚度的长度，并按三角面法向符号相加。上下投影的常数覆盖项相消，所以该方法允许同一竖线上存在多个实体区间，不依赖“只有下半管面接触垫层”的简化假设。

直纹垫层顶面是双线性面。每个细分单元的真实顶面在四顶点凸包内；两种对角线三角剖分包络之间的四面体体积约束顶面高度误差。等厚竖直区间与任意固定实体的交叠长度之差不超过其顶面平移量，因此这些四面体体积之和约束 **固定管体网格时** 的交叠离散误差。它不包括管体网格逼近误差。

| 管体网格偏差参数（m） | 管体三角面数 | 每跨垫层细分 | 交叠体积（m³） | 仅垫层离散误差上界（m³） |
| --- | ---: | ---: | ---: | ---: |
| 0.0001 | 799220 | 16 | 0.13992153991458856 | 0.005904908461996454 |
| 0.0001 | 799220 | 32 | 0.1399207292168788 | 0.0029524542309982355 |
| 0.000025 | 3166604 | 16 | 0.14010405577240578 | 0.005904908461996454 |
| 0.000025 | 3166604 | 32 | 0.14010325826457964 | 0.0029524542309982355 |
| 0.000025 | 3166604 | 128 | 0.14010280223758537 | 0.0007381135577495596 |

在相同的 32 次垫层细分下，两级管体网格交叠差为 **0.00018252904770085787 m³**；细网格的垫层从 32 次增至 128 次细分，交叠变化为 **0.000000456026994277714 m³**。垫层上界与两级网格差相加得到 **0.0009206426054504175 m³**，仅作为经验误差估计，不能当作全局严格误差界。

细管体网格的整体体积仍比完整原生管体低 **0.01939774537078165 m³**。因此，不能仅凭局部交叠的两级收敛差推断全局准确度，也不能把整体体积差当成交叠误差上界。本参考明确保留这项限制。Rhino 的网格偏差参数描述网格边中点相对曲面的偏差，并不提供整个曲面的已认证 Hausdorff 距离界，参见 [RhinoCommon MeshingParameters.Tolerance](https://developer.rhino3d.com/api/rhinocommon/rhino.geometry.meshingparameters/tolerance)。

积分器另通过 7 个解析检查：水平材料层位于长方体外、穿过底面、位于内部、穿过顶面；倾斜材料层裁切；以及同一竖线穿过两个互不相连实体。检查证据在 `integrations/rhino8/test_output/native_curve_independent_reference/integrator-self-check.json`。

## 复现

在仓库根目录执行以下 PowerShell 命令。这里编译的是独立取证小程序，不修改或重建生产插件。先选用一个新的输出目录以保留原有证据。

```powershell
$rhinoSystem = 'F:\Program Files\Rhino 8\System'
$probeRoot = Join-Path (Get-Location) '.tmp\curve-reference-reproduce'
$referenceOutput = Join-Path (Get-Location) 'integrations\rhino8\test_output\native_curve_reference_reproduce'
New-Item -ItemType Directory -Path $probeRoot -Force | Out-Null
New-Item -ItemType Directory -Path $referenceOutput -Force | Out-Null
& "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /target:exe /platform:x64 /optimize+ "/out:$probeRoot\ExtractPipe.exe" "/reference:$rhinoSystem\RhinoCommon.dll" "/reference:$rhinoSystem\Newtonsoft.Json.Rhino.dll" 'tools\curved_pipe_reference\ExtractPipe.cs'
if ($LASTEXITCODE -ne 0) { throw '独立取证程序编译失败' }
& "$probeRoot\ExtractPipe.exe" $rhinoSystem 'integrations\rhino8\testcases\native_curved_siphon.json' $referenceOutput
if ($LASTEXITCODE -ne 0) { throw '完整管体取证失败' }
& '.venv\Scripts\python.exe' -X utf8 'tools\verify_curved_pipe_reference.py' 'integrations\rhino8\testcases\native_curved_siphon.json' "$referenceOutput\independent-reference.json" "$referenceOutput\pipe-0.0001.json" "$referenceOutput\pipe-0.000025.json" --subdivisions 16 32
if ($LASTEXITCODE -ne 0) { throw '两级网格独立积分失败' }
& '.venv\Scripts\python.exe' -X utf8 'tools\verify_curved_pipe_reference.py' 'integrations\rhino8\testcases\native_curved_siphon.json' "$referenceOutput\independent-reference-fine128.json" "$referenceOutput\pipe-0.000025.json" --subdivisions 128
if ($LASTEXITCODE -ne 0) { throw '细分收敛独立积分失败' }
```

随后比较报告中的 `backfill_reference_using_native_complete_pipe`、`overlap_volume` 和各级误差项。JSON 的 `backfill_reference` 为保留旧式理想圆管体积后的修正量，不应与原生管体参考字段混用。新版独立积分器也会记录解析自检结果。

冻结参考保存输入几何、设置、地形、轴线、完整管体、两套网格和原始报告的哈希。`generate_native_curve_case.py` 重新生成测试时，先核对几何输入及轴线哈希，再复算开挖与垫层的散度积分；任何不一致都会拒绝继续沿用旧参考。执行以下命令只会沿用已复核的冻结参考，不会从生产数量生成预期值：

```powershell
& '.venv\Scripts\python.exe' -X utf8 'integrations\rhino8\testcases\generate_native_curve_case.py'
```

本轮执行该命令后，曲管快照 SHA-256 仍为 `e8e367e76971b7b4ceb1f8fc7b2bcdf2a55273d7a84939ae36f7854d2ee2024f`，算例几何和参数没有改变。
