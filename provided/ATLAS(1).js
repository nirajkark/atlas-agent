function setup(){
   loadInfo();
   setInterval(function(){loadInfo();}, 30000);
}

if (!String.prototype.format) {
  String.prototype.format = function() {
    var args = arguments;
    return this.replace(/%(\d+)/g, function(match, number) { 
      return typeof args[number] !== 'undefined'
        ? args[number]
        : match
      ;
    });
  };
}

var PageValues = new Map();

function getValue( k ){
    var v = PageValues.get(k);
    if (typeof v !== 'undefined' )
    	return v;
    else
    	return '';
}

function storeValue( e, v ){
   PageValues.set(e.id, v);
   e.innerHTML = v;
}

function setValue( e, v ){
    cleanWhitespace(e);
    e.innerHTML = v;
}

function getAllElements(){
    var dict={};
    var elem=document.getElementsByTagName('*')
    var i=0, e;
    while(e=elem[i++]){
        var result=e.id.match(/(.*)\[(\d+)\]\S*/);
        if(result){
            var id=result[1];
            if (dict[id]==null)
            	dict[id]=new Array();
            var subid=result[2];
            if (dict[id][subid]==null)
            	dict[id][subid]=new Array();
            dict[id][subid].push(e);
        }
        else {
            if (dict[e.id]==null)
            	dict[e.id]=new Array();
            dict[e.id].push(e);
        }
    }
    return dict;
}

var xmlDoc;
function loadXML( file, xml_parser ){
    xml_parser = typeof xml_parser !== 'undefined' ? xml_parser : parseXML;
    
    try //Internet Explorer
    {
	xmlDoc=new ActiveXObject('Microsoft.XMLDOM');
	xmlDoc.async=false;
	xmlDoc.onreadystatechange=xml_parser
	xmlDoc.load(file);
    }
    catch(e)
    {
	try //Firefox, Mozilla, Opera, etc.
	{
	    xmlDoc=document.implementation.createDocument('','',null);
	    xmlDoc.async=false;
	    xmlDoc.onload=xml_parser
	    xmlDoc.load(file);
	}
	catch(e)
	{
	    try //Google Chrome
	    {
		var xmlhttp = new window.XMLHttpRequest();
		xmlhttp.open('GET',file,false);
		xmlhttp.send(null);
		xmlDoc = xmlhttp.responseXML;
		xml_parser();
	    }
	    catch(e)
	    {
		error=e.message;
	    }
	}
    }
}

function cleanWhitespace(node) {
    if (node==null)
    	return;
        
    var notWhitespace = /\S/;
    for (var x = 0; x < node.childNodes.length; ++x) {
	var childNode = node.childNodes[x];
	if ((childNode.nodeType==3)&&(!notWhitespace.test(childNode.nodeValue))) {
	    // that is, if it's a whitespace text node
	    node.removeChild(node.childNodes[x]);
	    --x;
	}
	if (childNode.nodeType == 1) {
	    // elements can have text child nodes of their own
	    cleanWhitespace(childNode);
	}
    }
}

var AllElements = {};
function parseXML(){
    if(xmlDoc.documentElement==null || (document.all && xmlDoc.readyState !== 4)){
    	return;
    }
    
    cleanWhitespace(xmlDoc.documentElement);
    var partition = xmlDoc.documentElement.attributes.getNamedItem('partition').nodeValue;
    var typename = xmlDoc.documentElement.childNodes[0].attributes.getNamedItem('name').nodeValue;
    var params = xmlDoc.getElementsByTagName('attr');
    for (var i=0;i< params.length;i++)
    {
    	var n = partition + '.' + typename + '.' + params[i].attributes.getNamedItem('name').nodeValue;
        var a = AllElements[n];
        if (a) {
	    for(var key in a){
		if(a[key].length) {
		    for(var j=0;j< a[key].length;++j){
                    	var k=parseInt(key);
			storeValue(a[key][j], document.all?params[i].childNodes[k].text:params[i].childNodes[k].textContent);
                    }
                }
                else {
		    storeValue(a[key], document.all?params[i].childNodes[0].text:params[i].childNodes[0].textContent);
                }
	    }
        }
    }
}

function loadInfo(){
    AllElements = getAllElements();
    var URLs={};
    for(var key in AllElements){
        var result=key.match(/([^\.]+)\.([^\.]+)\.(.*)\.([^\.]+)/);
    	if (result)
        {
	    var url='/info/current/'
		    + result[1]
		    + '/is/' + result[2]
		    + '/' + result[2] + '.' + result[3];
	    URLs[url] = 0;
	}
    }
    for(var url in URLs){
        loadXML(url);
    }
    printHeader();
    printBeamStatus();
    printDataQuality();
    printBusyTable();
    updateHrefs();
    
    setDurationValue('ATLAS.RunParams.RunInfo.activeTime');
    setRecordedValue('ATLAS.RunParams.RunParams.recording_enabled');
    setHugeNumber('ATLAS.DF.HLTSV.Events.LVL1Events');
    setHugeNumber('ATLAS.DF.TopMIG-IS:HLT.info.OutputDeliveredEvents');
    setHugeNumber('ATLAS.DF.TopMIG-IS:HLT.Counters.Global.WritingTotalEvents');
    
    var list = document.getElementsByTagName("img");
    for (var i=0; i < list.length; ++i){
	list[i].src = (list[i].src + "?").replace(/\?.*/g, "?" + new Date().getTime());
    }
    
    var date = new Date(); 
    var datetime = ((date.getDate() < 10)?'0':'') + date.getDate() + '/'
    		 + (((date.getMonth()+1) < 10)?'0':'') + (date.getMonth()+1) + '/' + date.getFullYear() + ' '
		 + ((date.getHours() < 10)?'0':'') + date.getHours() + ':'
    		 + ((date.getMinutes() < 10)?'0':'') + date.getMinutes() + ':'
		 + ((date.getSeconds() < 10)?'0':'') + date.getSeconds();
    document.getElementById('lastUpdated').innerHTML = 'Last Update: ' + datetime;
}

function FormatInteger(num, length){
    return (num / Math.pow(10, length)).toFixed(length).substr(2);
}

function setDurationValue(id){
    var t = parseInt(getValue(id));
    var r = t%3600;
    setValue(document.getElementById(id), FormatInteger( (t-r)/3600, 2  ) + ':'
		+ FormatInteger( (r-r%60)/60, 2 ) + ':'
		+ FormatInteger( t%60, 2 ));
}

function setRecordedValue(id){
    var v = parseInt(getValue(id));
    setValue(document.getElementById(id), v==1?'Enabled':'Disabled');
}

function setHugeNumber(id){
    var n = getValue(id);
    var rx=/(\d+)(\d{3})/;
    setValue(document.getElementById(id), String(n).replace(/^\d+/, function(w){
        while(rx.test(w)){
            w= w.replace(rx, '$1,$2');
        }
        return w;
    }));
}

function printHeader(){
    var state=getValue('ATLAS.RunCtrl.RootController.state');
    var title='';
    if ( state == 'RUNNING' )
    {
	var mode=getValue('ATLAS.RunParams.Ready4Physics.ready4physics');
	setValue(document.getElementById('Header'), 'ATLAS is running in ' + (mode=='True'?'Physics':'StandBy') + ' mode');
    }
    else
    {
	state = state==''?'NONE':state;
	setValue(document.getElementById('Header'), 'ATLAS is not running (RC state=' + state + ')');
    }
}

function printBusyTable(){
    loadXML('/info/current/ATLAS/is/L1CT/L1CT.CTP.PerLumiBlock.BusyFractions', parseBusyInfo)
//    loadXML('L1CT.CTP.PerLumiBlock.BusyFractions', parseBusyInfo) // can be used for testing
}

function printComplexDeadtime(node, values, pos) {
    var text = ''
    for (var i=1; i < values.childNodes.length; i++) {
        var item = values.childNodes[i].childNodes[0].childNodes[0]
	if (item.childNodes[pos].textContent == 'True') {
	    if (text.length !== 0)
	    	text += ', '
	    name = i == values.childNodes.length-1 ? '<sup>sw</sup>' : '<sup>b' + (i-1) + '</sup>';
	    text += name + item.childNodes[0].textContent + '/' + item.childNodes[1].textContent
	}
    }
    if (text.length == 0) {
        node.parentNode.style.display = 'none'
        node.innerHTML = ''
    }
    else {
        node.parentNode.style.display = ''
        node.innerHTML = text
    }
}

function addBusyValue(frame, name, busy, enabled){
    if (name == '-') {
    	// ignore '-' names 
	return
    }
    
    var parent = document.createElement('div')
    frame.appendChild(parent)
    parent.className = 'progress'

    var value = document.createElement('div')
    parent.appendChild(value)
    value.className = 'progress-bar progress-bar-danger'
	    
    text = document.createElement('span')
    value.appendChild(text)

    if (enabled=='False') {
  	text.style.background = '#606060';	
    	text.innerHTML = name;
    } else {
    	var v = (busy*100.).toFixed(2);
    	value.style.width = v + '%';
    	text.innerHTML = name + ': ' + v + '%';
    }
}

function addBusyRow(table, v){
    addBusyValue(table, v.childNodes[5].textContent, parseFloat(v.childNodes[1].textContent), v.childNodes[0].textContent);
}

function clearTable(table) {
    table.innerHTML="";
}

function parseBusyInfo(){
    if(xmlDoc.documentElement==null || (document.all && xmlDoc.readyState !== 4)){
    	return;
    }
    cleanWhitespace(xmlDoc.documentElement)
    
    var attrs = xmlDoc.getElementsByTagName('attr');
    globalTable = document.getElementById('GlobalBusyTable');
    subsystemsTable = document.getElementById('SubsystemsBusyTable');
    roibTable = document.getElementById('RoIBBusyTable');
    
    clearTable(globalTable);
    clearTable(subsystemsTable);
    clearTable(roibTable);
    
    for (var i=0; i < attrs.length; i++)
    {
    	name = attrs[i].attributes.getNamedItem('name').nodeValue

	if (name == 'ctpcore_objects') {
	    var busies = attrs[i].childNodes;
	    var deadTime = 0;
	    for (var n=0; n < busies.length; n++) {
		var v = busies[n].childNodes[0];
		
		if (v.childNodes[5].textContent == "CTP-DRND") {
		    var f = parseFloat(v.childNodes[1].textContent);
		    addBusyValue(RoIBBusyTable, "to CTP", f, v.childNodes[0].textContent);
		}
		else if (v.childNodes[5].textContent == "CTP-RSLT") {
		    var f = parseFloat(v.childNodes[1].textContent);
		    deadTime += f;
		    addBusyValue(globalTable, "Subdetectors", f, v.childNodes[0].textContent);
		}
		else if (v.childNodes[5].textContent == "Simple" 
			|| v.childNodes[5].textContent == "Complex0") {
		    deadTime += parseFloat(v.childNodes[1].textContent);
		    addBusyRow(globalTable, v);	
		}
		else if (v.childNodes[5].textContent == "Complex1") {
		    addBusyRow(globalTable, v);	
		}
	    }    
	    addBusyValue(globalTable, "Total Dead-time", deadTime, v.childNodes[0].textContent);
	    continue;
	}
	
	if (name == 'dead_time_settings') {
	    node = document.getElementById('SimpleDeadtime')
	    values = attrs[i].childNodes[0].childNodes[0].childNodes[0].childNodes[0].childNodes[0];
	    console.log(values);
	    if (values.childNodes[1].childNodes[0].textContent === 'True'){
	    	node.innerHTML = values.childNodes[0].childNodes[0].textContent;
	    }
	    else{
	    	node.innerHTML = 'Off';
	    }
	    
	    values = attrs[i].childNodes[0].childNodes[0]
	    printComplexDeadtime(document.getElementById('Complex'), values, 2);
	    
	    continue;
	}
	
	if (name == 'ctpout_cables') {    		
	    for (var n=0; n < attrs[i].childNodes.length; n++){
	    	addBusyRow(subsystemsTable, attrs[i].childNodes[n].childNodes[0]);
	    }
	    continue;
	}
	
	if (name == 'l1calo_busies' || name == 'muctpi_busy') {
	    for (var n=0; n < attrs[i].childNodes.length; n++){
	    	addBusyRow(roibTable, attrs[i].childNodes[n].childNodes[0]);
	    }
	    continue;
	}
    }
}

function printBeamStatus(){
    var state=parseInt(getValue('initial.LHC.StableBeamsFlag.value'));
    var value=parseInt(getValue('initial.LHC.BeamEnergy.value'));

    var a=document.getElementById('beam').parentNode;
    a.className = state==1 ? 'progress-bar progress-bar-success progress-bar-striped active' : 'progress-bar progress-bar-info';
    a.style.width = value * 100./a.getAttribute('aria-valuemax') + "%";
    setValue(document.getElementById('beam'), value + ' GeV');
}

function getDataQualityColor(id){
    var s=parseInt(getValue(id));
    var c='#000000';
    if ( s==0 ) {
	c='#aaaaaa';
    } else if ( s==1 ) {
	c='#ee0000';
    } else if ( s==2 ) {
	c='#ffdc00';
    } else if ( s==3 ) {
	c='#00ee00';
    }
    return c;
}

function printDataQuality(){    
    var all = document.getElementById("DataQuality").childNodes;
    for (var i=0; i < all.length; i++) {
    	if ( typeof all[i].type !== 'undefined' ) {
	    all[i].style.background = getDataQualityColor(all[i].getAttribute('data-ref'));
	}
    }
}

function updateHrefs(){
    var id = 'ATLAS.RunParams.TrigConfL1BgKey.L1BunchGroupKey';
    var key=getValue(id);
    document.getElementById(id).href=document.getElementById(id).href.format(key);
    
    var smk = getValue('ATLAS.RunParams.TrigConfSmKey.SuperMasterKey');
    var l1k = getValue('ATLAS.RunParams.TrigConfL1PsKey.L1PrescaleKey');
    var hltk = getValue('ATLAS.RunParams.TrigConfHltPsKey.HltPrescaleKey');
    var ref = document.getElementById('Trigger.Keys').href
    document.getElementById('Trigger.Keys').href = ref.format(smk, l1k, hltk);
}
