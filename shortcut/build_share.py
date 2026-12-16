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
        action('downloadurl', WFURL=text(endpoint), WFHTTPMethod='POST', WFHTTPBodyType='Form',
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
        post(url, field('files', wrap('WFTokenAttachmentParameterState', attach(item)), 5))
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
