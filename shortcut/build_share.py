"""Generate generic iPad Share Sheet workflows. No endpoint or key is embedded."""
import plistlib
from pathlib import Path
from uuid import uuid4

def wrap(kind, value):
    return dict(WFSerializationType=kind, Value=value)

def attach(value):
    return wrap("WFTextTokenAttachment", value)

def text(value):
    if isinstance(value, str):
        return wrap("WFTextTokenString", dict(string=value))
    return wrap("WFTextTokenString", dict(string="\ufffc", attachmentsByRange={"{0, 1}": value}))

def field(name, value, kind=0):
    item = dict(WFKey=text(name), WFItemType=kind, WFValue=value)
    return wrap("WFDictionaryFieldValue", dict(WFDictionaryFieldValueItems=[item]))

def fields(**values):
    items = [dict(WFKey=text(name), WFItemType=0, WFValue=text(value)) for name, value in values.items()]
    return wrap("WFDictionaryFieldValue", dict(WFDictionaryFieldValueItems=items))

def workflow(label):
    actions = []
    def action(name, **params):
        uid = str(uuid4()).upper()
        params['UUID'] = uid
        actions.append(dict(WFWorkflowActionIdentifier='is.workflow.actions.'+name, WFWorkflowActionParameters=params))
        return dict(Type='ActionOutput', OutputUUID=uid)

    config = action('gettext', WFTextActionText='')
    data = action('detect.dictionary', WFInput=attach(config))
    url, key = [action('getvalueforkey', WFInput=attach(data), WFDictionaryKey=k,
                       WFGetDictionaryValueType='Value') for k in ['url', 'key']]
    receive = label == '接收文字'
    headers = field('X-EasyDrop-Key', text(key))
    def value(obj, k):
        return action('getvalueforkey', WFInput=attach(obj), WFDictionaryKey=k, WFGetDictionaryValueType='Value')
    def post(endpoint, form):
        return action('downloadurl', WFURL=text(endpoint), WFHTTPMethod='POST', WFHTTPBodyType='Form',
                      WFHTTPHeaders=headers, WFFormValues=form)
    group = str(uuid4()).upper()
    item = dict(Type='Variable', VariableName='Repeat Item')
    if receive:
        result = action('downloadurl', WFURL=text(url), WFHTTPMethod='GET', WFHTTPHeaders=headers)
        items = value(result, 'items')
        action('repeat.each', GroupingIdentifier=group, WFControlFlowMode=0, WFInput=attach(items))
        body = value(item, 'text')
        ack = value(item, 'ack')
        action('setclipboard', WFInput=attach(body), WFLocalOnly=True)
        post(ack, field('copied', text('1')))
    else:
        # Compare with local sample types so the result is independent of iPad language.
        samples = [action('gettext', WFTextActionText='EasyDrop'),
                   action('url', WFURLActionURL=['https://example.com/'])]
        types = [action('getitemtype', WFInput=attach(v)) for v in samples]
        action('repeat.each', GroupingIdentifier=group, WFControlFlowMode=0, WFInput=attach(dict(Type='ExtensionInput')))
        kind = action('getitemtype', WFInput=attach(item))
        conditions = []
        for sample in types:
            uid = str(uuid4()).upper()
            conditions.append(uid)
            action('conditional', GroupingIdentifier=uid, WFControlFlowMode=0, WFCondition=4,
                   WFInput=dict(Type='Variable', Variable=attach(kind)), WFConditionalActionString=text(sample))
            post(url, field('text', text(item)))
            action('conditional', GroupingIdentifier=uid, WFControlFlowMode=1)
        # Keep ordinary photos on the native file path. Shortcuts has no binary range reader.
        def detail(prop):
            return action('properties.files', WFInput=attach(item), WFContentItemPropertyName=prop)
        size = detail('File Size')
        megabytes = action('format.filesize', WFFileSize=attach(size), WFFileSizeFormat='Megabytes',
                           WFFileSizeIncludeUnits=False)
        number = action('number', WFNumberActionNumber=text(megabytes))
        large = str(uuid4()).upper()
        action('conditional', GroupingIdentifier=large, WFControlFlowMode=0, WFCondition=2,
               WFInput=dict(Type='Variable', Variable=attach(number)), WFNumberValue=64)
        name = action('getitemname', WFInput=attach(item))
        extension = detail('File Extension')
        digest = action('hash', WFInput=attach(item), WFHashType='SHA256')
        begin = post(url, fields(operation='begin'))
        batch = value(begin, 'batch')
        encoded = action('base64encode', WFInput=attach(item), WFEncodeMode='Encode', WFBase64LineBreakMode='None')
        pieces = action('text.match', text=text(encoded), WFMatchTextPattern='.{1,4194304}')
        inner = str(uuid4()).upper()
        action('repeat.each', GroupingIdentifier=inner, WFControlFlowMode=0, WFInput=attach(pieces))
        post(url, fields(operation='part', batch=batch, index=dict(Type='Variable', VariableName='Repeat Index 2'),
                         piece=dict(Type='Variable', VariableName='Repeat Item 2')))
        action('nothing')
        action('repeat.each', GroupingIdentifier=inner, WFControlFlowMode=2)
        post(url, fields(operation='finish', batch=batch, name=name, extension=extension, sha256=digest))
        action('conditional', GroupingIdentifier=large, WFControlFlowMode=1)
        post(url, field('files', wrap('WFTokenAttachmentParameterState', attach(item)), 5))
        action('conditional', GroupingIdentifier=large, WFControlFlowMode=2)
        for uid in reversed(conditions):
            action('conditional', GroupingIdentifier=uid, WFControlFlowMode=2)
    action('repeat.each', GroupingIdentifier=group, WFControlFlowMode=2)
    action('nothing')
    return dict(WFWorkflowName=label, WFWorkflowTypes=[] if receive else ['ActionExtension'], WFWorkflowActions=actions,
        WFWorkflowHasShortcutInputVariables=not receive, WFWorkflowMinimumClientVersion=900,
        WFWorkflowMinimumClientVersionString='900', WFWorkflowClientVersion='2605',
        WFWorkflowIcon=dict(WFWorkflowIconStartColor=255 if label.endswith('手机') else 463140863, WFWorkflowIconGlyphNumber=59511),
        WFWorkflowInputContentItemClasses=['WFGenericFileContentItem','WFImageContentItem','WFAVAssetContentItem',
            'WFPDFContentItem','WFTextContentItem','WFURLContentItem','WFRichTextContentItem'],
        WFWorkflowImportQuestions=[dict(ActionIndex=0, Category='Parameter', ParameterKey='WFTextActionText',
            Text='请粘贴 EasyDrop 安装页中“'+label+'”的配置。', DefaultValue='')])

if __name__ == '__main__':
    for device, label in [('phone','发到手机'), ('pc','发到电脑'), ('clipboard','接收文字')]:
        Path('.local/'+device+'.shortcut').write_bytes(plistlib.dumps(workflow(label)))
