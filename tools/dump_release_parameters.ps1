<#
.SYNOPSIS
Dump the built-in defaults of the LC-MS parameter object of one MS-DIAL Console release.

.DESCRIPTION
Loads the release's own assemblies, constructs MsdialLcmsParameter exactly as the Console's
LC-MS reader does (new MsdialLcmsParameter(), ConfigParser.ReadForLcmsParameter), and writes,
for every property path the method-file reader assigns, the CLR type, the default value and,
for enums, the member names and values. It also writes the LBM queries the release ships,
which "Searched lipid class" selects from.

tools/generate_schema.py --print-targets writes the list of property paths this script reads.

Tested with Windows PowerShell 5.1 against the windows-net48 asset of the release. The net8
assets (Linux, macOS) carry the same managed assemblies; loading them from PowerShell 7 should
work the same way but has not been tested.

.EXAMPLE
python3 tools/generate_schema.py --print-targets > targets.json
powershell -NoProfile -ExecutionPolicy Bypass -File tools/dump_release_parameters.ps1 `
    -Release path\to\unzipped-release -Targets targets.json -Out schema\sources\release-dump-lcms-5.5.261105.json
#>
param(
    [Parameter(Mandatory = $true)][string]$Release,
    [Parameter(Mandatory = $true)][string]$Targets,
    [Parameter(Mandatory = $true)][string]$Out
)
$ErrorActionPreference = 'Stop'
$inv = [Globalization.CultureInfo]::InvariantCulture
$dir = (Resolve-Path $Release).Path

[AppDomain]::CurrentDomain.add_AssemblyResolve({
    param($sender, $eventArgs)
    $name = (New-Object Reflection.AssemblyName($eventArgs.Name)).Name
    foreach ($ext in '.dll', '.exe') {
        $candidate = Join-Path $dir ($name + $ext)
        if (Test-Path $candidate) { return [Reflection.Assembly]::LoadFrom($candidate) }
    }
    return $null
})

$lcms = [Reflection.Assembly]::LoadFrom((Join-Path $dir 'MsdialLcMsApi.dll'))
$common = [Reflection.Assembly]::LoadFrom((Join-Path $dir 'Common.dll'))
$parameterType = $lcms.GetType('CompMs.MsdialLcmsApi.Parameter.MsdialLcmsParameter', $true)
$parameter = [Activator]::CreateInstance($parameterType)

function Format-Value($value) {
    if ($null -eq $value) { return @{ kind = 'null'; text = $null } }
    $t = $value.GetType()
    if ($t.IsEnum) { return @{ kind = 'enum'; text = $value.ToString() } }
    switch ($t.FullName) {
        'System.Single' { return @{ kind = 'float'; text = $value.ToString('R', $inv) } }
        'System.Double' { return @{ kind = 'double'; text = $value.ToString('R', $inv) } }
        'System.Int32' { return @{ kind = 'int'; text = $value.ToString($inv) } }
        'System.Boolean' { return @{ kind = 'bool'; text = $value.ToString() } }
        'System.String' { return @{ kind = 'string'; text = $value } }
    }
    if ($value -is [System.Collections.ICollection]) { return @{ kind = 'collection'; text = $value.Count.ToString($inv) } }
    return @{ kind = 'other'; text = $t.FullName }
}

function Get-Member-Info($type, $name) {
    $flags = [Reflection.BindingFlags]'Public, Instance'
    $p = $type.GetProperty($name, $flags)
    if ($null -ne $p) { return @{ member = $p; type = $p.PropertyType } }
    $f = $type.GetField($name, $flags)
    if ($null -ne $f) { return @{ member = $f; type = $f.FieldType } }
    throw "No public property or field '$name' on $($type.FullName)"
}

$result = [ordered]@{}
$paths = Get-Content -Raw -Path $Targets | ConvertFrom-Json
foreach ($path in $paths) {
    $current = $parameter
    $type = $parameterType
    foreach ($part in $path.Split('.')) {
        $info = Get-Member-Info $type $part
        $type = $info.type
        if ($null -ne $current) { $current = $info.member.GetValue($current) }
    }
    $underlying = [Nullable]::GetUnderlyingType($type)
    $valueType = if ($null -ne $underlying) { $underlying } else { $type }
    $formatted = Format-Value $current
    $entry = [ordered]@{
        clr_type = $valueType.FullName
        nullable = ($null -ne $underlying)
        value_kind = $formatted.kind
        value = $formatted.text
    }
    if ($valueType.IsEnum) {
        $entry.enum_names = @([Enum]::GetNames($valueType))
        $entry.enum_values = @([Enum]::GetValues($valueType) | ForEach-Object { [int]$_ })
    }
    $result[$path] = $entry
}

# The LBM queries "Searched lipid class" selects from (LbmQueryParcer.GetLbmQueries(isLabUseOnly: false)).
$parser = $common.GetType('CompMs.Common.Parser.LbmQueryParcer', $true)
$queries = $parser.GetMethod('GetLbmQueries', [Type[]]@([bool])).Invoke($null, @($false))
$queryList = @()
$lbmClassType = $null
foreach ($q in $queries) {
    if ($null -eq $lbmClassType) { $lbmClassType = $q.LbmClass.GetType() }
    $queryList += [ordered]@{ lbm_class = $q.LbmClass.ToString(); adduct = $q.AdductType.ToString(); ion_mode = $q.IonMode.ToString() }
}
$defaultSelection = @()
foreach ($q in $parameter.LipidQueryContainer.LbmQueries) {
    if ($q.IsSelected) { $defaultSelection += ($q.LbmClass.ToString() + ' ' + $q.AdductType.ToString() + ' ' + $q.IonMode.ToString()) }
}

$identity = $common.GetType('CompMs.Common.MsdialBuildIdentity', $false)
$dump = [ordered]@{
    generator = 'tools/dump_release_parameters.ps1'
    parameter_type = $parameterType.FullName
    build_display_version = if ($null -ne $identity) { [string]$identity.GetProperty('DisplayVersion').GetValue($null) } else { $null }
    build_commit = if ($null -ne $identity) { [string]$identity.GetProperty('FullCommitId').GetValue($null) } else { $null }
    targets = $result
    lbm_class_names = @([Enum]::GetNames($lbmClassType))
    lbm_queries_public = $queryList
    default_lipid_query_selection_count = $defaultSelection.Count
    default_lipid_query_count = $parameter.LipidQueryContainer.LbmQueries.Count
    default_solvent_type = $parameter.LipidQueryContainer.SolventType.ToString()
}
$json = $dump | ConvertTo-Json -Depth 6
$outPath = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Out)
[IO.File]::WriteAllText($outPath, $json + "`n", (New-Object Text.UTF8Encoding($false)))
Write-Host "Wrote $Out ($($result.Count) targets, $($queryList.Count) LBM queries)"
