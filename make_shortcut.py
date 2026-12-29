"""Generate a private unsigned share-sheet shortcut with the sender key."""
from settings import key
import argparse
import plistlib
import uuid

INPUT = {"Type": "ExtensionInput"}


def action(identifier, **parameters):
    return {"WFWorkflowActionIdentifier": f"is.workflow.actions.{identifier}", "WFWorkflowActionParameters": parameters}


def new_id():
    return str(uuid.uuid4()).upper()


def output(name, output_id):
    return {"OutputName": name, "OutputUUID": output_id, "Type": "ActionOutput"}


def attachment(value):
    return {"Value": value, "WFSerializationType": "WFTextTokenAttachment"}


def text_token(value):
    return {"Value": {"attachmentsByRange": {"{0, 1}": value}, "string": "￼"}, "WFSerializationType": "WFTextTokenString"}


def plain_text(string):
    return {"Value": {"string": string}, "WFSerializationType": "WFTextTokenString"}


def post(field):
    fields = [field, {"WFItemType": 0, "WFKey": plain_text("key"), "WFValue": plain_text(key("sender"))}]
    if args.summarize:
        fields.append({"WFItemType": 0, "WFKey": plain_text("summarize"), "WFValue": plain_text("true")})
    return action(
        "downloadurl",
        UUID=new_id(),
        WFURL=ENDPOINT,
        WFHTTPMethod="POST",
        WFHTTPBodyType="Form",
        ShowHeaders=False,
        WFFormValues={"Value": {"WFDictionaryFieldValueItems": fields}, "WFSerializationType": "WFDictionaryFieldValue"},
    )


def text_field(key, value):
    return {"WFItemType": 0, "WFKey": plain_text(key), "WFValue": text_token(value)}


def file_field(key, value):
    return {"WFItemType": 5, "WFKey": plain_text(key),
            "WFValue": {"Value": attachment(value), "WFSerializationType": "WFTokenAttachmentParameterState"}}


def conditional(name, output_id, condition, when_true, when_false, **test):
    group = new_id()
    variable = {"Type": "Variable", "Variable": attachment(output(name, output_id))}
    return [
        action("conditional", GroupingIdentifier=group, WFControlFlowMode=0, WFCondition=condition,
               WFInput=variable, **test),
        *when_true,
        action("conditional", GroupingIdentifier=group, WFControlFlowMode=1),
        *when_false,
        action("conditional", GroupingIdentifier=group, WFControlFlowMode=2),
    ]


def type_is(type_id, expected, when_true, when_false):
    return conditional("Type", type_id, 4, when_true, when_false, WFConditionalActionString=expected)


def send_link_or_file(send_file):
    """Whatever isn't plainly a file or text. Web pages arrive under a few type names, so look for a
    link rather than matching them, and treat anything without one as a file."""
    links = new_id()
    return [
        action("detect.link", UUID=links, WFInput=attachment(INPUT)),
        *conditional("URLs", links, 100, [post(text_field("url", output("URLs", links)))], send_file),
    ]


def build():
    type_id = new_id()
    send_text = [post(text_field("text", INPUT))]
    send_file = [post(file_field("file", INPUT))]
    return {
        "WFWorkflowName": "Summarize for Kindle" if args.summarize else "Send to Kindle",
        "WFWorkflowClientVersion": "4046.0.2.2",
        "WFWorkflowMinimumClientVersion": 900,
        "WFWorkflowMinimumClientVersionString": "900",
        "WFWorkflowIcon": {"WFWorkflowIconStartColor": 463140863, "WFWorkflowIconGlyphNumber": 61440},
        "WFWorkflowTypes": ["ActionExtension"],
        "WFWorkflowHasShortcutInputVariables": True,
        "WFWorkflowHasOutputFallback": False,
        "WFWorkflowImportQuestions": [],
        "WFQuickActionSurfaces": [],
        "WFWorkflowInputContentItemClasses": [
            "WFURLContentItem", "WFSafariWebPageContentItem", "WFPDFContentItem",
            "WFGenericFileContentItem", "WFStringContentItem", "WFRichTextContentItem",
        ],
        "WFWorkflowOutputContentItemClasses": [],
        "WFWorkflowActions": [
            action("getitemtype", UUID=type_id, WFInput=attachment(INPUT)),
            *type_is(type_id, "PDF", send_file,
                     type_is(type_id, "File", send_file,
                             type_is(type_id, "Text", send_text,
                                     type_is(type_id, "Rich text", send_text, send_link_or_file(send_file))))),
        ],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("server")
    parser.add_argument("output")
    parser.add_argument("--summarize", action="store_true")
    args = parser.parse_args()
    if not args.server.startswith("https://"):
        parser.error("Supply an HTTPS server URL")
    ENDPOINT = args.server.rstrip("/") + "/api/kindle/share"
    with open(args.output, "xb") as stream:
        plistlib.dump(build(), stream, fmt=plistlib.FMT_BINARY)
