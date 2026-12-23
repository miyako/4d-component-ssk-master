//%attributes = {}
// Runs in a host project that has the ssk component installed.
// Answers the questions in request.json through the public API; the Python side compares.

var $param : Text
var $r : Real
$r:=Get database parameter(User param value; $param)

var $folder : 4D.Folder
$folder:=Folder($param)

var $request; $answer; $rezept; $q; $selection : Object
$request:=JSON Parse($folder.file("request.json").getText())
$answer:={version: Application version; count: {}; get: []; query: []}

$rezept:=cs.ssk.Rezept.new()

var $name : Text
For each ($name; $request.count)
	$answer.count[$name]:=$rezept[$name].length
End for each 

For each ($q; $request.get)
	$answer.get.push($rezept.get($q.master; $q.code))
End for each 

For each ($q; $request.query)
	$answer.query.push($rezept[$q.master].query($q.where; $q.value).length)
End for each 

$answer.kisai:=$rezept.記載事項等[0]
$answer.kouhi:=$rezept.公費().parse($request.payer)

$folder.file("answer.json").setText(JSON Stringify($answer))

QUIT 4D
