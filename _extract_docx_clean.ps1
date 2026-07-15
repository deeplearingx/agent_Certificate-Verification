Add-Type -AssemblyName System.IO.Compression.FileSystem

$docxPath = "d:\code\certificate-verification\agent-certificate-verification-main\文档核验系统任务分工与代码开发规范.docx"
$zip = [System.IO.Compression.ZipFile]::OpenRead($docxPath)
$entry = $zip.GetEntry("word/document.xml")
$stream = $entry.Open()
$reader = New-Object System.IO.StreamReader($stream)
$content = $reader.ReadToEnd()
$reader.Close()
$zip.Dispose()

# Remove XML tags but keep text content between <w:t> tags
# Also handle <w:br/> for line breaks
$text = $content

# Replace <w:p> with newlines to indicate paragraph breaks
$text = $text -replace '<w:p[^>]*>', "`n"
$text = $text -replace '</w:p>', "`n"
$text = $text -replace '<w:br[^>]*/>', "`n"
$text = $text -replace '<w:t[^>]*>', ''
$text = $text -replace '</w:t>', ''
$text = $text -replace '<w:tab[^>]*/>', "`t"

# Remove all remaining XML tags
$text = $text -replace '<[^>]+>', ''

# Decode XML entities
$text = $text -replace '&amp;', '&'
$text = $text -replace '&lt;', '<'
$text = $text -replace '&gt;', '>'
$text = $text -replace '&quot;', '"'
$text = $text -replace '&apos;', "'"
$text = $text -replace '&#xD;', "`r"
$text = $text -replace '&#x[A-Fa-f0-9]+;', ''

# Remove leading/trailing whitespace per line
$lines = $text -split "`n" | ForEach-Object { $_.Trim() } | Where-Object { $_ -ne '' }
$lines -join "`n"
