"""Minimal ISO 20022 subset: pain.001 (initiation), pacs.008 (FI credit transfer),
pacs.002 (payment status report). Parsing is namespace-tolerant for hand-rolled test messages."""
from __future__ import annotations
import xml.etree.ElementTree as ET
from datetime import date

NS = "urn:iso:std:iso:20022:tech:xsd"
def _q(tag): return f"{{{NS}}}{tag}"
def _sub(el, path):
    cur = el
    for part in path.split("/"):
        cur = cur.find(_q(part)) if cur is not None else None
    return cur
def _txt(el, path):
    n = _sub(el, path)
    return n.text if n is not None else None

def build_pain001(msg_id, dbtr_name, dbtr_acct, amount_minor, currency, cdtr_name, cdtr_acct, end_to_end_id):
    amt = f"{amount_minor / 100:.2f}"
    root = ET.Element(_q("Document"))
    pain = ET.SubElement(root, _q("CstmrCdtTrfInitn"))
    grp = ET.SubElement(pain, _q("GrpHdr"))
    ET.SubElement(grp, _q("MsgId")).text = msg_id
    ET.SubElement(grp, _q("CreDtTm")).text = date.today().isoformat() + "T00:00:00"
    ET.SubElement(grp, _q("NbOfTxs")).text = "1"
    pmt = ET.SubElement(pain, _q("PmtInf"))
    ET.SubElement(pmt, _q("PmtInfId")).text = msg_id + "-P1"
    ET.SubElement(pmt, _q("PmtMtd")).text = "TRF"
    dbtr_blk = ET.SubElement(pmt, _q("Dbtr"))
    ET.SubElement(dbtr_blk, _q("Nm")).text = dbtr_name
    dbtr_acct_el = ET.SubElement(pmt, _q("DbtrAcct"))
    ET.SubElement(ET.SubElement(dbtr_acct_el, _q("Id")), _q("IBANORO")).text = dbtr_acct
    cdt = ET.SubElement(pmt, _q("CdtTrfTxInf"))
    ET.SubElement(ET.SubElement(cdt, _q("PmtId")), _q("EndToEndId")).text = end_to_end_id
    amt_el = ET.SubElement(cdt, _q("Amt"))
    instd = ET.SubElement(amt_el, _q("InstdAmt")); instd.attrib["Ccy"] = currency; instd.text = amt
    cdtr_blk = ET.SubElement(cdt, _q("Cdtr"))
    ET.SubElement(cdtr_blk, _q("Nm")).text = cdtr_name
    cdtr_acct_el = ET.SubElement(cdt, _q("CdtrAcct"))
    ET.SubElement(ET.SubElement(cdtr_acct_el, _q("Id")), _q("IBANORO")).text = cdtr_acct
    ET.register_namespace("", NS)
    return ET.tostring(root, encoding="unicode")

def build_pacs008(msg_id, dbtr_acct, cdtr_acct, amount_minor, currency, end_to_end_id):
    amt = f"{amount_minor / 100:.2f}"
    root = ET.Element(_q("Document"))
    pacs = ET.SubElement(root, _q("FIToFICstmrCdtTrf"))
    grp = ET.SubElement(pacs, _q("GrpHdr"))
    ET.SubElement(grp, _q("MsgId")).text = msg_id
    ET.SubElement(grp, _q("CreDtTm")).text = date.today().isoformat() + "T00:00:00"
    cdt = ET.SubElement(pacs, _q("CdtTrfTxInf"))
    ET.SubElement(ET.SubElement(cdt, _q("PmtId")), _q("EndToEndId")).text = end_to_end_id
    amt_el = ET.SubElement(cdt, _q("Amt"))
    instd = ET.SubElement(amt_el, _q("InstdAmt")); instd.attrib["Ccy"] = currency; instd.text = amt
    db = ET.SubElement(ET.SubElement(cdt, _q("DbtrAcct")), _q("Id"))
    ET.SubElement(ET.SubElement(db, _q("Othr")), _q("Id")).text = dbtr_acct
    cd = ET.SubElement(ET.SubElement(cdt, _q("CdtrAcct")), _q("Id"))
    ET.SubElement(ET.SubElement(cd, _q("Othr")), _q("Id")).text = cdtr_acct
    ET.register_namespace("", NS)
    return ET.tostring(root, encoding="unicode")

def build_pacs002(msg_id, org_end_to_end_id, status, reason=""):
    root = ET.Element(_q("Document"))
    pacs = ET.SubElement(root, _q("FIToFIPmtStsRpt"))
    grp = ET.SubElement(pacs, _q("GrpHdr"))
    ET.SubElement(grp, _q("MsgId")).text = msg_id
    tx = ET.SubElement(pacs, _q("TxInfAndSts"))
    ET.SubElement(ET.SubElement(tx, _q("OrgnlPmtId")), _q("EndToEndId")).text = org_end_to_end_id
    ET.SubElement(tx, _q("TxSts")).text = status
    if reason:
        ET.SubElement(tx, _q("StsRsnInf")).text = reason
    ET.register_namespace("", NS)
    return ET.tostring(root, encoding="unicode")

def parse_pain001(xml_str):
    root = ET.fromstring(xml_str)
    pain = root.find(_q("CstmrCdtTrfInitn")) or root
    grp = _sub(pain, "GrpHdr")
    pmt = pain.find(_q("PmtInf"))
    tx = pmt.find(_q("CdtTrfTxInf")) if pmt is not None else None
    return {
        "msg_id": _txt(grp, "MsgId"),
        "dbtr_name": _txt(pmt, "Dbtr/Nm"),
        "dbtr_acct": _txt(pmt, "DbtrAcct/Id/IBANORO"),
        "end_to_end_id": _txt(tx, "PmtId/EndToEndId"),
        "amount_minor": int(round(float(_txt(tx, "Amt/InstdAmt").replace(",", "")) * 100)),
        "currency": _sub(tx, "Amt/InstdAmt").attrib.get("Ccy", "GHS"),
        "cdtr_name": _txt(tx, "Cdtr/Nm"),
        "cdtr_acct": _txt(tx, "CdtrAcct/Id/IBANORO"),
    }

def parse_pacs008(xml_str):
    root = ET.fromstring(xml_str)
    pacs = root.find(_q("FIToFICstmrCdtTrf")) or root
    grp = _sub(pacs, "GrpHdr")
    tx = pacs.find(_q("CdtTrfTxInf"))
    return {
        "msg_id": _txt(grp, "MsgId"),
        "end_to_end_id": _txt(tx, "PmtId/EndToEndId"),
        "amount_minor": int(round(float(_txt(tx, "Amt/InstdAmt").replace(",", "")) * 100)),
        "currency": _sub(tx, "Amt/InstdAmt").attrib.get("Ccy", "GHS"),
        "dbtr_acct": _txt(tx, "DbtrAcct/Id/Othr/Id"),
        "cdtr_acct": _txt(tx, "CdtrAcct/Id/Othr/Id"),
    }
