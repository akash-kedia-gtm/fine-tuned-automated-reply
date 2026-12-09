"""Offline, conservative email-pair cleaner. Python 3.10+ and pandas.
Copy cleaning_rules.example.json to cleaning_rules.json and set system_prompt to the
exact prompt used by your own records. Configure retained names and private terms locally.
Run dry-run first, then apply using the same input, rules and output directory.
The dry-run saves hashes and totals only. Apply refuses an unverified plan.
The candidate is pending human review. The original is only ever opened for reading.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from importlib.metadata import PackageNotFoundError, version

import pandas as pd

def offline(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "urllib.Request"}:
        raise RuntimeError("Network calls are disabled.")

sys.addaudithook(offline)
os.umask(0o077)
BASE = Path(__file__).resolve().parent
PACK = dict(ensure_ascii=False, separators=(",", ":"), allow_nan=False)
SCHEMA = {
    "recipient": {"name": str, "relationship": str},
    "incoming_email": {"subject": str, "body": str},
    "conversation_summary": str, "business_facts": [str],
    "campaign_context": {"campaign": str, "objective": str, "stage": str},
}
HTML = re.compile(r"</?(?:html|body|div|p|br|a|span|table|ul|ol|li|blockquote|b|i|strong|em|style|script|img|section|pre|h[1-6])\b[^>]*>", re.I)
GREET = re.compile(r"^\s*(?:hi|hey|hello|dear)[ ,]+([^\W\d_]+(?:[-’'][^\W\d_]+)?)", re.I)
WORD = re.compile(r"[^\W\d_]+(?:[-’'][^\W\d_]+)*")
NAME = r"[A-ZÀ-ÖØ-Þ][a-zà-öø-ÿ]+(?:[-’'][A-ZÀ-ÖØ-Þ]?[a-zà-öø-ÿ]+)*"
PERSON_VERB = r"(?i:is the contact|asks?|asked|wants?|wanted|needs?|said|says|sent|called|replied|owns?|handles?|signed|agreed|confirmed|requested|approved|joined|checks|will (?:review|check|approve|send|sign)|can sign|is our|is your|is my|is their|is a colleague)\b"
NON_NAMES = set("A An And Are As Ask At Before But By Can Check Did Do Does For From Have He Her Here Hi His How I If In Is It Let My No Not Of On Once One Or Our Please She So Start That The Their Them Then There These They This Those To Use We What When Where Which Who Why With Would Yes You Your".lower().split())
HARD = {
    "email address": r"(?<![\w.+-])[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b",
    "phone number": r"(?<!\w)(?:\+\d{1,3}[ -]?(?:\(\d{2,4}\)|\d{2,4})[ -]?\d{3,4}[ -]?\d{3,4}|(?:\(\d{3}\)[ .-]?|\d{3}[ .-])\d{3}[ .-]\d{4}|\d{10,15})(?!\w)",
    "credential": r"(?:-----BEGIN [A-Z ]*PRIVATE KEY-----|\b(?:sk-[A-Za-z0-9_-]{15,}|gh[pousr]_[A-Za-z0-9]{18,}|AKIA[A-Z0-9]{16})\b|\b(?:password|api[ _-]?key|access[ _-]?token|client[ _-]?secret)\s*[:=]\s*[\"']?[^\s\"'<>]{4,})",
    "personal or financial identifier": r"\b(?:\d{3}-\d{2}-\d{4}|(?:\d[ -]?){13,19}\b|[A-Z]{2}\d{2}[A-Z0-9]{11,30})\b",
    "street address": r"\b\d{1,6}\s+(?:[A-Za-z.-]+\s+){1,4}(?:Street|St\.|Road|Rd\.|Avenue|Ave\.|Lane|Ln\.|Boulevard)\b",
}
SOFT = {
    "possible confidential detail": r"\b(?:under nda|unannounced|confidential|internal[- ]only|unreleased|private pricing|secret pricing|do not distribute|not for distribution)\b",
    "link or private identifier": r"(?:https?://|www\.|\b[A-Za-z]{1,5}-\d{4,}\b|\b\d{6,9}\b)",
}
HARD = {k: re.compile(v, re.I if k != "personal or financial identifier" else 0) for k,v in HARD.items()}
SOFT = {k: re.compile(v, re.I) for k,v in SOFT.items()}
QUOTE = re.compile(r"(?m)^(?:>.*|On [^\n]{3,180} wrote:|[- ]*Original Message[- ]*)$")
MAYBE_NOISE = re.compile(r"(?im)^(?:(?:sure[,! ]+)?(?:here(?: is|'s|’s)|below is) [^\n]{0,55}(?:reply|draft|response|email)\s*[:.]|(?:assistant|draft reply|response)\s*:|```|--\s*$|(?:best regards|kind regards|regards|cheers|thanks),?\s*$|this (?:e-?mail|message) (?:is confidential|and any attachments))")
AUTO = re.compile(r"(?im)^(?:automatic reply|auto(?:matic)?[- ]response|out of (?:the )?office|delivery status notification|undeliverable)\b")
PUNCT_END = re.compile(r"(?:\.\.\.|…|[,;:]|\b(?:and|because|which|the))\s*$", re.I)

def sha(b): return hashlib.sha256(b).hexdigest()

def strict_json(text):
    def pairs(p):
        d = dict(p)
        if len(d) != len(p): raise ValueError("duplicate JSON key")
        return d
    def invalid(_): raise ValueError("non-finite JSON number")
    return json.loads(text, object_pairs_hook=pairs, parse_constant=invalid)

def schema_ok(v, s):
    if s is str: return isinstance(v, str) and bool(v.strip())
    if isinstance(s, list): return isinstance(v, list) and bool(v) and all(schema_ok(x, s[0]) for x in v)
    return isinstance(v, dict) and v.keys() == s.keys() and all(schema_ok(v[k], t) for k,t in s.items())

def unpack(line, rules):
    obj = strict_json(line.decode("utf-8"))
    if not isinstance(obj, dict) or set(obj) != {"messages"}: raise ValueError("outer schema")
    m = obj["messages"]
    if not isinstance(m, list) or len(m) != 3: raise ValueError("message count")
    for msg, role in zip(m, ("system","user","assistant")):
        if not schema_ok(msg, {"role":str, "content":str}) or msg["role"] != role: raise ValueError("message schema or order")
    if m[0]["content"] != rules["system_prompt"]: raise ValueError("system prompt differs")
    user = strict_json(m[1]["content"])
    if not schema_ok(user, SCHEMA): raise ValueError("user field or type")
    for _, value in fields(user): value.encode("utf-8")
    m[2]["content"].encode("utf-8")
    return obj, user

def fields(obj, path=()):
    if isinstance(obj, str): yield path,obj
    elif isinstance(obj, list):
        for i,v in enumerate(obj): yield from fields(v,path+(i,))
    else:
        for k,v in obj.items(): yield from fields(v,path+(k,))

def assign(obj, path, v):
    for key in path[:-1]: obj = obj[key]
    obj[path[-1]] = v

def word_pattern(s, flags=0):
    return re.compile(r"(?<!\w)" + re.escape(s) + r"(?!\w)", flags)

def pkg(name):
    try: return version(name)
    except PackageNotFoundError: return None

def write(path, data):
    if isinstance(data,str): data=data.encode()
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(data)
    os.replace(f.name, path)

# Optional OS-native recognizer. No model downloads or network requests.
NATIVE_SOURCE = r'''
#import <Foundation/Foundation.h>
#import <NaturalLanguage/NaturalLanguage.h>
int main(void) { @autoreleasepool {
  NSData *data = [[NSFileHandle fileHandleWithStandardInput] readDataToEndOfFile];
  NSArray *records = [NSJSONSerialization JSONObjectWithData:data options:0 error:nil];
  NSMutableArray *result = [NSMutableArray array];
  NLTagger *tagger = [[NLTagger alloc] initWithTagSchemes:@[NLTagSchemeNameType]];
  for (NSArray *parts in records) { @autoreleasepool {
    NSMutableSet *names = [NSMutableSet set];
    for (NSString *text in parts) {
      tagger.string = text;
      NSRange all = NSMakeRange(0,text.length);
      [tagger setLanguage:NLLanguageEnglish range:all];
      [tagger enumerateTagsInRange:all unit:NLTokenUnitWord scheme:NLTagSchemeNameType
               options:NLTaggerOmitWhitespace|NLTaggerOmitPunctuation|NLTaggerJoinNames
               usingBlock:^(NLTag tag, NSRange r, BOOL *stop) {
        if ([tag isEqual:NLTagPersonalName]) [names addObject:[text substringWithRange:r]];
      }];
    }
    [result addObject:[[names allObjects] sortedArrayUsingSelector:@selector(compare:)]];
  }}
  NSData *out = [NSJSONSerialization dataWithJSONObject:result options:0 error:nil];
  [[NSFileHandle fileHandleWithStandardOutput] writeData:out];
} return 0; }
'''
def native_suggestions(records):
    with tempfile.TemporaryDirectory() as d:
        src=Path(d)/"names.m"
        exe=Path(d)/"names"
        src.write_text(NATIVE_SOURCE)
        subprocess.run(["/usr/bin/clang","-w","-fobjc-arc","-fmodules-cache-path="+d,"-framework","Foundation","-framework","NaturalLanguage",str(src),"-o",str(exe)], capture_output=True, check=True)
        proc=subprocess.run([str(exe)], input=json.dumps(records).encode(), capture_output=True, check=True)
        return json.loads(proc.stdout)

class Privacy:
    def __init__(self, rules):
        self.engine = self.anon = None
        self.scans = self.ops = 0
        self.model = None
        self.status = "Unavailable locally"
        self.bs = pkg("beautifulsoup4")
        self.html_seen = self.html_parsed = 0
        self.company = [word_pattern(v,re.I) for v in rules["company_confidential_terms"] if v.strip()]
        self.company += [re.compile(v,re.I) for v in rules["company_confidential_regexes"]]
        if not all(pkg(v) for v in ("presidio-analyzer","presidio-anonymizer","spacy")): return
        model = next((m for m in rules["local_spacy_models"] if importlib.util.find_spec(m)),None)
        if not model:
            self.status = "Unavailable: no installed configured local spaCy model"
            return
        import spacy
        from presidio_analyzer import AnalyzerEngine, Pattern, PatternRecognizer
        from presidio_analyzer.nlp_engine import SpacyNlpEngine
        from presidio_anonymizer import AnonymizerEngine
        from presidio_anonymizer.entities import OperatorConfig
        nlp=SpacyNlpEngine(models=[{"lang_code":"en","model_name":model}])
        nlp.nlp={"en":spacy.load(model)}
        self.engine=AnalyzerEngine(nlp_engine=nlp,supported_languages=["en"])
        self.anon=AnonymizerEngine()
        self.operator=OperatorConfig
        if self.company:
            self.engine.registry.add_recognizer(PatternRecognizer(supported_entity="COMPANY_CONFIDENTIAL",patterns=[Pattern(f"private_{i}",v.pattern,1.0) for i,v in enumerate(self.company)]))
        self.model=model
        self.status="Ran locally"
    def scan(self,text):
        if not self.engine: return []
        self.scans+=1
        supported=set(self.engine.get_supported_entities(language="en"))
        target={"PERSON","EMAIL_ADDRESS","PHONE_NUMBER","CREDIT_CARD","IBAN_CODE","US_SSN","IP_ADDRESS","COMPANY_CONFIDENTIAL"}
        return self.engine.analyze(text=text,entities=sorted(supported & target),language="en",score_threshold=0.5)
    def replace(self, text, hits):
        if not hits: return text
        if self.anon:
            from presidio_analyzer import RecognizerResult
            self.ops+=1
            spans=[]; operators={}
            for i,(s,e,alias) in enumerate(hits):
                tag=f"ALIAS_{i}"
                spans.append(RecognizerResult(tag,s,e,1.0))
                operators[tag]=self.operator("replace",{"new_value":alias})
            # Anonymize separately to prevent any library-level merging of adjacent entities.
            for span in reversed(spans):
                segment=text[span.start:span.end]
                local=RecognizerResult(span.entity_type,0,len(segment),1.0)
                value=self.anon.anonymize(text=segment,analyzer_results=[local],operators=operators).text
                text=text[:span.start]+value+text[span.end:]
            return text
        for s,e,v in reversed(hits): text=text[:s]+v+text[e:]
        return text

@dataclass
class Record:
    line:int
    user:dict
    outer:dict
    reply:str
    flags:dict=field(default_factory=dict)
    hold:set=field(default_factory=set)
    edits:collections.Counter=field(default_factory=collections.Counter)
    signals:set=field(default_factory=set)
    privacy:bool=False
    uncertain:dict=field(default_factory=dict)
    unsupported:list=field(default_factory=list)
    used:set=field(default_factory=set)
    serialized:bytes=b""
    def flag(self,code,detail=""):
        if detail not in self.flags.setdefault(code,[]): self.flags[code].append(detail)
    def withhold(self,reason):
        self.hold.add(reason); self.privacy=True
    def texts(self): return [v for _,v in fields(self.user)] + [self.reply]

def noise(text, rec, rules, priv, incoming=None):
    if HTML.search(text):
        priv.html_seen+=1
        if not priv.bs:
            rec.withhold("HTML needs Beautiful Soup"); return text
        from bs4 import BeautifulSoup, Comment
        soup=BeautifulSoup(text,"html.parser"); priv.html_parsed+=1
        if any(tag.name not in {"html","body","div","p","br","span","b","i","em","strong"} or tag.attrs for tag in soup.find_all()) or soup.find(string=lambda x:isinstance(x,Comment)):
            rec.withhold("complex HTML needs review"); return text
        for tag in soup.find_all("br"): tag.replace_with("\n")
        for tag in soup.find_all(["p","div"]): tag.insert_after("\n")
        text=soup.get_text();rec.edits["simple HTML fields"]+=1
    before=text
    text=re.sub(r"[ \t]+(?=\n|$)","",text.replace("\r\n","\n").replace("\r","\n")).strip("\n")
    if before!=text: rec.edits["whitespace fields"]+=1
    if incoming is not None:
        for prefix in rules["approved_wrapper_lines"]:
            if text.startswith(prefix+"\n") and GREET.match(text[len(prefix):].lstrip()):
                text=text[len(prefix):].lstrip("\n");rec.edits["wrapper lines"]+=1;break
        # Remove only an explicitly quoted trailing copy of the entire input.
        quote=re.search(r"(?m)\n(?:On [^\n]{1,180} wrote:\n)?((?:>[^\n]*(?:\n|$))+)$",text)
        norm=lambda s:" ".join(s.split())
        if quote and text[:quote.start()].strip() and norm(re.sub(r"(?m)^> ?","",quote[1]))==norm(incoming):
            text=text[:quote.start()].rstrip("\n");rec.edits["duplicate quoted emails"]+=1
    for tail in rules["approved_boilerplate_suffixes"]:
        if text.endswith("\n"+tail) and text[:-len(tail)].strip():
            text=text[:-len(tail)].rstrip("\n");rec.edits["known signature lines"]+=1
    for old,new in rules["approved_spelling"].items():
        text,n=word_pattern(old).subn(lambda _:new,text)
        rec.edits["approved spellings"]+=n
    if QUOTE.search(text) or MAYBE_NOISE.search(text):rec.flag("Possible wrapper, quote or signature")
    return text

BUSINESS_NAME = re.compile(r"\b(?:"+NAME+r"\s+){1,3}(?:Medical|Industries|Group|Partners|Corp(?:oration)?|Ltd|LLC|Inc|Holdings|Technologies|Systems|Consulting|Solutions|Bank|Ventures)\b")
def protected(rules, text):
    return [m.span() for m in BUSINESS_NAME.finditer(text)]+[m.span() for term in rules["protected_terms"] for m in word_pattern(term,re.I).finditer(text)]

def overlaps(start, end, spans):
    return any(start < stop and end > begin for begin,stop in spans)

def person_context(text, start, end):
    left=text[max(0,start-46):start]
    right=text[end:end+55]
    return bool(
        re.search(r"\b(?:Hi|Hey|Dear|Hello|ask|tell|contact as|Mr\.|Ms\.|Mrs\.|Dr\.|cc|my colleague|your colleague|our colleague|named|spoke (?:with|to))\s*$",left,re.I)
        or re.match(r"[’']s\b",right)
        or (re.search(r"\bwith\s+$",left,re.I) and re.match(r"\s+(?:handling|reviewing|managing|checking|approving)\b",right,re.I))
        or re.match(r"\s+"+PERSON_VERB,right)
    )

ORG_WORDS=set("finance legal marketing sales engineering security support service product operations management enterprise professional starter team customer manager admin approval report business deal data hub pilot forecast pipeline rep leads buyer status draft contacts inquiries updated teams implementation success facilities development billing europe northern east west north stage first second third next monday tuesday wednesday thursday friday saturday sunday january february march april may june july august september october november december".split())

def pseudonymize(rec,rules,priv,roster,dictionary,pool,prior_aliases):
    retain={s.casefold() for s in rules["retain_names"]}|{s.casefold() for s in prior_aliases}
    common={s.casefold() for s in rules["ambiguous_names"]}
    confirmed={s.casefold() for s in rules["confirmed_other_people"]}
    name=rec.user["recipient"]["name"]
    all_fields=dict(fields(rec.user))
    all_fields[("reply",)]=rec.reply
    people={name}
    # The native tagger can return a greeting plus the name as one span.
    cleaned_signals=set()
    for signal in rec.signals:
        signal=re.sub(r"^(?:hi|hey|hello|dear|imagine|suppose|ask|tell)\s+", "", signal.strip(), flags=re.I)
        if re.fullmatch(NAME+r"(?:[ -]"+NAME+r")*",signal):
            cleaned_signals.add(signal)
    rec.signals=cleaned_signals
    possibilities=set(rec.signals)
    greeting=GREET.match(rec.reply)
    if greeting and greeting[1].casefold() not in {name.casefold(),name.split()[0].casefold()}:
        rec.flag("Greeting differs from recipient")
        possibilities.add(greeting[1])
    possible_unknown=set()
    for path,text in all_fields.items():
        for m in re.finditer(r"(?<!\w)"+NAME+r"(?!\w)",text):
            word=m[0]; folded=word.casefold()
            if word in roster or folded in confirmed or (word in dictionary and person_context(text,*m.span())):
                possibilities.add(word)
            elif person_context(text,*m.span()) and folded not in NON_NAMES | ORG_WORDS:
                possible_unknown.add(word)
    if len(name.split())>1:
        # A first-name greeting is positive evidence of the shortened form.
        if greeting and greeting[1].casefold()==name.split()[0].casefold():
            possibilities.add(greeting[1])
    for candidate in sorted(possibilities | possible_unknown):
        folded=candidate.casefold()
        if folded in retain or folded==name.casefold() or any(w.casefold() in retain for w in candidate.split()):continue
        if (" " in candidate and (any(w.casefold() in NON_NAMES | ORG_WORDS for w in candidate.split()) or BUSINESS_NAME.fullmatch(candidate))):continue
        if folded in NON_NAMES or folded in {v.casefold() for v in rules["protected_terms"]}:continue
        if folded in ORG_WORDS and folded not in common:continue
        matches=[(t,m) for t in all_fields.values() for m in word_pattern(candidate).finditer(t)
                 if not overlaps(m.start(),m.end(),protected(rules,t))]
        if not matches:continue
        has_anchor=any(person_context(t,*m.span()) for t,m in matches)
        is_greeting=greeting and folded==greeting[1].casefold()
        is_native=candidate in rec.signals
        if (folded in confirmed or is_greeting or (folded not in common and
                (candidate in roster or (candidate in dictionary and is_native) or ((candidate in dictionary or is_native) and has_anchor)))
                or (folded in common and has_anchor)):
            if " " in candidate and folded not in confirmed:
                rec.flag("Possible additional person");rec.privacy=True
                rec.uncertain[candidate]=next(path for path,t in all_fields.items() if t==matches[0][0])
            else:people.add(candidate)
        elif (is_native or candidate in possible_unknown) and folded not in ORG_WORDS:
            rec.flag("Possible additional person");rec.privacy=True
            rec.uncertain[candidate]=next(path for path,t in all_fields.items() if t==matches[0][0])
    if len(name.split())>1 and any(w.casefold() in retain for w in name.split()):
        rec.withhold("structured recipient overlaps retained identity");return
    if not re.fullmatch(NAME+r"(?:[ -]"+NAME+r")*",name) and name.casefold() not in retain:
        rec.withhold("ambiguous structured recipient");return
    if name.casefold() in {s.casefold() for s in rules["protected_terms"]}:
        rec.withhold("recipient overlaps protected public term");return
    # Map long and short forms together only with explicit evidence; ambiguous partial names go to review.
    aliases={}
    for p in [name]+sorted(people-{name},key=lambda x:(-len(x),x)):
        key=p.casefold()
        if key in retain or key in aliases:continue
        if p!=name and len(name.split())>1 and key==name.split()[0].casefold() and greeting and key==greeting[1].casefold():
            aliases[key]=aliases[name.casefold()]
            continue
        choices=[v for v in pool if v not in rec.used and v.casefold() not in retain]
        if not choices:raise ValueError("Fictional name pool exhausted")
        index=int(sha(f"{rec.line}|{key}".encode())[:16],16)%len(choices)
        aliases[key]=choices[index];rec.used.add(choices[index])
    # Ignore public spans and lexical uses of ambiguous first names.
    if not aliases:return
    matcher=re.compile(r"(?<!\w)(?:"+"|".join(re.escape(k) for k in sorted(aliases,key=len,reverse=True))+r")(?!\w)",re.I)
    for path,text in all_fields.items():
        lock=protected(rules,text)
        hits=[]
        for m in matcher.finditer(text):
            p=m[0];key=p.casefold()
            if overlaps(*m.span(),lock):continue
            anchored=person_context(text,*m.span())
            if re.search(r"\bgo to\s+$",text[:m.start()],re.I) and re.match(r"\s+for\b",text[m.end():],re.I):
                anchored=True
            known_field=path==("recipient","name") or (path==("conversation_summary",) and m.start()==0 and key==name.casefold())
            if key in common and not (anchored or known_field):
                if p[:1].isupper() and key not in {"may","june","april","august","will"}:
                    rec.flag("Ambiguous name or ordinary word");rec.privacy=True
                    rec.uncertain[p]=path
                continue
            if not p[:1].isupper() and not (known_field or anchored):
                rec.flag("Ambiguous lowercase name");rec.privacy=True
                rec.uncertain[p]=path
                continue
            hits.append((*m.span(),aliases[key]))
        if hits:
            changed=priv.replace(text,hits)
            rec.edits["name occurrences"]+=len(hits)
            if path==("reply",):rec.reply=changed
            else:assign(rec.user,path,changed)
SMALL="zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
TENS="twenty thirty forty fifty sixty seventy eighty ninety".split()
VALUES={**{w:i for i,w in enumerate(SMALL)},**{w:i*10 for i,w in enumerate(TENS,2)}}
MAG={"hundred":100,"thousand":1000,"million":1000000,"billion":1000000000}
NUMWORD="(?:"+"|".join([*VALUES,*MAG])+")"
DIG=r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
NUM=re.compile(r"(?<!\w)(?:"+DIG+r"|"+NUMWORD+r"(?:(?:[- ]| and )"+NUMWORD+r")*)(?!\w)",re.I)
UNITS="pump order rep seat day week month year hour minute second percent dollar pound euro contact deal stage team record email call account meeting user license licence step example option question field pipeline document report task row lead seller person people buyer company purchase branch location customer".split()
UNIT=re.compile(r"(?:\s*[-–]\s*|\s*)("+r"|".join(sorted(UNITS,key=len,reverse=True))+r")(?:s|es)?\b|\s*(%)",re.I)
RELATIVE=re.compile(r"\b(?:next|last|this) (?:year|month|quarter|week|Monday|Tuesday|Wednesday|Thursday|Friday)\b",re.I)
def numbers(text):
    for m in NUM.finditer(text):
        val=m[0].lower()
        if val[0].isdigit():
            from decimal import Decimal
            n=Decimal(val.replace(",",""))
        else:
            words=re.findall(r"[a-z]+",val)
            # Adjacent independent numbers ('one or two') are separate matches.
            total=current=0
            for w in words:
                if w in VALUES:current+=VALUES[w]
                elif w=="hundred":current=max(1,current)*100
                elif w in MAG:total+=max(1,current)*MAG[w];current=0
            n=total+current
        unit=UNIT.match(text[m.end():])
        u=(unit[1] or "percent").lower() if unit else ""
        if text[max(0,m.start()-1):m.start()] in {"$","£","€"}:u="currency"
        end=m.end()+(unit.end() if unit else 0)
        yield n,u,m.start(),end

def quality(rec,rules,low,high,known_aliases):
    if any(AUTO.search(v) for v in [rec.user["incoming_email"]["subject"],rec.user["incoming_email"]["body"],rec.reply]):
        rec.flag("Possible automated message")
    if any(word_pattern(k,re.I).search(rec.reply) for k in rules["off_voice_phrases"]):
        rec.flag("Configured off-voice phrase")
    words=len(rec.reply.split())
    if words<low or words>high:rec.flag("Reply length outlier",f"{words} words")
    if PUNCT_END.search(rec.reply):rec.flag("Possible incomplete ending")
    inputs=[v for _,v in fields(rec.user)]
    counts={(v,u) for t in inputs for v,u,_,_ in numbers(t)}
    all_values={v for v,_ in counts}
    for n,unit,start,end in numbers(rec.reply):
        # A bare number can be a pronoun, a list item, or an idiom. Keep it lower priority.
        if n not in all_values or (unit and (n,unit) not in counts):
            label="Quantity or unit needs support" if unit else "Number without an explicit unit"
            phrase=rec.reply[start:end]
            # Never expose IDs, rates or price amounts in a report.
            show=("value withheld" if unit in {"currency","percent","dollar","pound","euro"} or len(str(n))>4 else phrase)
            rec.flag(label,show)
            rec.unsupported.append((start,end))
    input_text="\n".join(inputs).lower()
    for m in RELATIVE.finditer(rec.reply):
        if m[0].lower() not in input_text:
            rec.flag("Relative time appears only in reply",m[0]);rec.unsupported.append(m.span())
    for alias in sorted(known_aliases):
        if word_pattern(alias).search(rec.reply) and not any(word_pattern(alias).search(t) for t in inputs):
            rec.flag("Person appears only in reply",alias)

def serialize(rec):
    inner=rec.outer["messages"][1]["content"]
    if strict_json(inner)!=rec.user:rec.outer["messages"][1]["content"]=json.dumps(rec.user,**PACK)
    rec.outer["messages"][2]["content"]=rec.reply
    return json.dumps(rec.outer,**PACK).encode()+b"\n"

def run(data,rules,prior=None):
    rows=[];roster=set();tokens=set()
    priv=Privacy(rules)
    raw_lines=data.split(b"\n")
    if raw_lines and raw_lines[-1]==b"":raw_lines.pop()
    for i,line in enumerate(raw_lines):
        n=prior["lines"][i] if prior else i+1
        try:obj,u=unpack(line,rules)
        except (ValueError,TypeError,UnicodeError,RecursionError) as exc:
            rec=Record(n,{},{},"")
            desc=str(exc) if str(exc) in {"duplicate JSON key","outer schema","message count","message schema or order","system prompt differs","user field or type","non-finite JSON number"} else "unreadable JSON or encoding"
            rec.withhold("Structure: "+desc);rows.append(rec);continue
        rec=Record(n,u,obj,obj["messages"][2]["content"])
        rows.append(rec);roster.add(u["recipient"]["name"])
        for t in rec.texts():tokens.update(w.casefold() for w in re.findall(r"[^\W\d_]+",t))
    if not rows:raise ValueError("Empty input")
    pool=prior["pool"] if prior else [s for s in rules["fictional_first_names"] if s.casefold() not in tokens]
    if len(set(s.casefold() for s in pool))!=len(pool):raise ValueError("Duplicate aliases in rules")
    dictionary=Path("/usr/share/dict/propernames")
    proper=set(dictionary.read_text().splitlines()) if dictionary.is_file() else set()
    native="Disabled"
    valid=[r for r in rows if r.outer]
    sizes=pd.Series([len(r.reply.split()) for r in valid],dtype="float64")
    q1,q3=sizes.quantile([0.25,0.75]) if not sizes.empty else (0,0)
    iqr=(q3-q1)*rules["length_iqr_multiplier"]
    low=max(rules["minimum_reply_words"],q1-iqr)
    high=min(rules["maximum_reply_words"],q3+iqr)
    if prior:low,high=prior["length_bounds"]
    if not priv.engine and rules["use_macos_name_suggestions"] and platform.system()=="Darwin" and Path("/usr/bin/clang").exists() and valid:
        try:
            names=native_suggestions([r.texts() for r in valid])
            if len(names)!=len(valid):raise ValueError("Incomplete local name scan")
            for rec,signals in zip(valid,names):rec.signals=set(signals)
            native="Ran locally"
        except (OSError,subprocess.CalledProcessError) as ex:
            native="Unavailable ("+type(ex).__name__+")"
    for rec in valid:
        for t in rec.texts():
            if any(p.search(t) for p in priv.company):rec.withhold("company-declared confidential term")
            for key,p in HARD.items():
                if p.search(t):rec.withhold(key)
            for key,p in SOFT.items():
                if p.search(t):rec.flag(key);rec.privacy=True
            for hit in priv.scan(t):
                if hit.entity_type=="PERSON":rec.signals.add(t[hit.start:hit.end])
                else:rec.withhold("local privacy recognizer: "+hit.entity_type)
        if rec.hold:continue
        mail=rec.user["incoming_email"]
        mail["body"]=noise(mail["body"],rec,rules,priv)
        rec.reply=noise(rec.reply,rec,rules,priv,mail["body"])
        if any(HTML.search(t) for path,t in fields(rec.user) if path!=("incoming_email","body")):rec.withhold("HTML in structured metadata")
        if not rec.reply.strip() or not mail["body"].strip():rec.withhold("empty after cleaning")
        if rec.hold:continue
        prior_names=pool if prior else []
        pseudonymize(rec,rules,priv,roster,proper,pool,prior_names)
        if rec.hold:continue
        quality(rec,rules,low,high,prior_names if prior else rec.used)
        rec.serialized=serialize(rec)
        unpack(rec.serialized,rules)
    groups=collections.defaultdict(list)
    for row,line in zip(rows,raw_lines):
        if row.outer:
            original,original_user=unpack(line,rules)
            original["messages"][1]["content"]=original_user
            fingerprint=json.dumps(original,sort_keys=True,**PACK).encode()
        else:fingerprint=line.rstrip(b"\r")
        groups[sha(fingerprint)].append(row)
    for group in groups.values():
        if len(group)>1:
            for row in group:row.flag("Exact duplicate input line",", ".join(str(x.line) for x in group if x is not row))
    return rows,pool,[low,high],priv,native

COLUMNS=["Source line","Candidate line","Priority","Why review","Incoming context","Reply context","Decision to make"]
COMMON_CAPS=set("A An And Are As Ask At Before But By Can Could Check Did Do Does Each Even Every For From Have He Her Here Hey Hi How I If In Is It Let Look My No Once One Open Or Our Please She So Some Start That The Their Them Then There These They This Those To Try Two Use We What When Where Which Who Why With Would Yes You Your".split())
def safe_excerpt(text,rules,pool):
    if any(p.search(text) for p in [*HARD.values(),*SOFT.values()]):return "[Context withheld for privacy]"
    allowed=COMMON_CAPS|set(rules["retain_names"])|set(pool)|{w for term in rules["protected_terms"] for w in term.split()}|{"CRM"}
    text=re.sub(r"(?:[$£€]\s*\d[\d.,]*|\b\d[\d,]*(?:\.\d+)?\s*%|\b\d{4,}\b)", "[value]",text)
    text=re.sub(r"(?<!\w)[A-Z][\w’'-]*",lambda m:m[0] if m[0].split("'")[0].split("’")[0] in allowed else "[term]",text)
    return " ".join(text.split())

def focus(text,start=0,end=None,limit=205):
    end=start if end is None else end
    left=max(0,start-65);right=min(len(text),max(left+limit,end+45))
    if left:left=text.find(" ",left,start)+1 or left
    if right<len(text):
        stop=text.rfind(" ",max(left,end),right)
        if stop>left:right=stop
    return ("…" if left else "")+text[left:right].strip()+("…" if right<len(text) else "")

def report_rows(rows,rules,pool):
    output=[];rank=0
    for r in rows:
        if not r.hold:rank+=1
        if not r.flags and not r.hold:continue
        why=list(sorted(r.hold))
        for code,details in r.flags.items():
            show=", ".join(x for x in details if x) if not r.privacy else ""
            why.append(code+(" ("+show+")" if show else ""))
        priority="1 · Held" if r.hold else "2 · Privacy or identity" if (r.privacy or any(x in r.flags for x in ("Person appears only in reply","Greeting differs from recipient"))) else "3 · Check context" if ("Quantity or unit needs support" in r.flags or "Relative time appears only in reply" in r.flags) else "4 · Wording or format"
        if r.uncertain and not r.hold and not r.flags.keys() & SOFT.keys():
            incoming=reply=""
            changed=dict(fields(r.user));changed[("reply",)]=r.reply
            for candidate,path in sorted(r.uncertain.items(),key=lambda kv:(str(kv[1]),kv[0])):
                t=changed[path]
                match=word_pattern(candidate,re.I).search(t)
                if not match:continue
                masked=t[:match.start()]+"[person?]"+t[match.end():]
                excerpt=".".join(map(str,path))+" — "+safe_excerpt(focus(masked,match.start()),rules,pool)
                if path==("reply",) and not reply:reply=excerpt
                elif path!=("reply",) and not incoming:incoming=excerpt
        elif r.hold or r.privacy:
            incoming=reply="[Context withheld for privacy]"
        else:
            original=r.user["incoming_email"]["body"]
            issue_pos=r.unsupported[0] if r.unsupported else (0,0)
            short=focus(r.reply,*issue_pos)
            evidence=[original,*r.user["business_facts"],r.user["conversation_summary"]]
            # Choose the input sentence sharing the most distinctive words with the flagged clause.
            stop=set("the and this that from with will your have then them they would could which into only about can our one two need should what does their hi hey".split())|{x.lower() for x in pool}|{x.lower() for x in rules["retain_names"]}
            def topical(t):return {w.lower().rstrip("s") for w in WORD.findall(t) if len(w)>2}-stop
            phrase=r.reply[issue_pos[0]:issue_pos[1]]
            target=topical(short); specific=topical(phrase)
            def score(t):
                vocab=topical(t)
                return len(vocab&target)+4*len(vocab&specific)
            inp=max(evidence,key=score) if r.unsupported else original
            word=next((m for m in WORD.finditer(inp) if m[0].lower().rstrip("s") in specific),None)
            position=word.start() if word else 0
            incoming=safe_excerpt(focus(inp,position),rules,pool)
            reply=safe_excerpt(short,rules,pool)
        action=("Check the masked term. Is it a person, product, or ordinary word?" if r.uncertain and not r.hold and not r.flags.keys() & SOFT.keys() else "Inspect privately before release." if r.hold or r.privacy else
                "Check who was intended and whether the example is supported." if "Person appears only in reply" in r.flags or "Greeting differs from recipient" in r.flags else
                "Is the value supported, hypothetical, or an ordinary expression?" if r.unsupported else
                "Keep the wording, edit after review, or exclude.")
        output.append([r.line,None if r.hold else rank,priority," | ".join(why),incoming,reply,action])
    df=pd.DataFrame(output,columns=COLUMNS)
    for col in ["Incoming context","Reply context"]:
        df[col]=df[col].map(lambda value: "'"+value if value.lstrip().startswith(("=","+","-","@")) else value)
    df["Candidate line"]=df["Candidate line"].astype("Int64")
    return df.sort_values(["Priority","Source line"])

def summary(rows,plan,priv,native,rules,candidate_sha,queue,verify_note):
    eligible=[r for r in rows if not r.hold]
    flags=collections.Counter(k for r in rows for k in [*r.flags,*r.hold])
    edits=sum((r.edits for r in eligible),collections.Counter())
    reviewed=sum(bool(r.flags) for r in eligible)
    lines=[
        "# Email cleaning report","",
        f"**{len(rows)} source lines · {len(eligible)} candidate records · {len(queue)} records in the review queue.**","",
        f"{len(rows)-len(eligible)} held out. {reviewed} candidate records have open flags. {len(eligible)-reviewed} have no automatic flags. Human approval is pending for the dataset.",
        "", "## What changed","",
        f"{sum(bool(+r.edits) for r in eligible)} candidate records received content edits. {sum(bool(r.used) for r in eligible)} records received fictional names.",
        "", "| Applied change | Occurrences or fields |","|---|---:|",
        *[f"| {k} | {edits[k]} |" for k in ["name occurrences","simple HTML fields","duplicate quoted emails","wrapper lines","known signature lines","approved spellings","whitespace fields"]],
        "", "## What needs a decision","", "Queue counts overlap. Each affected source line appears once in the CSV. A missing number match is a prompt for review. Figures may be examples, and bare numbers may be ordinary expressions.",
        "", "| Reason | Source lines |","|---|---:|",*[f"| {k} | {v} |" for k,v in flags.most_common()],
        "", "The CSV shows a short passage chosen by word overlap. Sensitive rows omit excerpts. For an ambiguous name, [person?] shows where the match occurred. Unrecognized capitalized terms and some financial values are masked in shared excerpts. Candidate line numbers refer to the private candidate.",
        "", "## Tools and limits","",
        f"- Python {platform.python_version()} ran JSON parsing, schema validation, regular expressions, hashing and name substitution. pandas {pd.__version__} calculated length thresholds and wrote the queue.",
        f"- Microsoft Presidio analyzer/anonymizer: {priv.status}. Analyzer fields scanned: {priv.scans}. Anonymizer fields changed: {priv.ops}. Local spaCy model: {priv.model or 'none used'}.",
        f"- Installed offline components: presidio-analyzer {pkg('presidio-analyzer') or 'absent'}, presidio-anonymizer {pkg('presidio-anonymizer') or 'absent'}, spaCy {pkg('spacy') or 'absent'}, Beautiful Soup {priv.bs or 'absent'}. No packages or models were downloaded.",
        f"- macOS Natural Language person-name suggestions: {native}. Its suggestions need corroboration for automatic replacement. Structured recipients, confirmed people, boundaries and contextual rules were checked locally.",
        f"- Fields with recognized email HTML: {priv.html_seen}. Fields parsed with Beautiful Soup: {priv.html_parsed}. Only simple, text-only formatting is eligible for automatic conversion.",
        f"- Configured company-declared terms: {len(rules['company_confidential_terms'])}. Configured confidential patterns: {len(rules['company_confidential_regexes'])}. Unknown secrets and ambiguous identities may escape detection. No external requests or generative review were used.",
        "- Duplicate lines and length outliers are flags. There was no deduplication, splitting, rewriting of claims, or training.",
        "", "## Verification and reuse","",
        f"- Original SHA-256: `{plan['source_sha256']}`",
        f"- Candidate SHA-256: `{candidate_sha}`",
        f"- Dry-run fingerprint matched apply. Every emitted physical line reparsed and passed the exact system prompt, message order, and typed user-schema checks. {verify_note}",
        "- Fictional aliases are consistent within one source line, including the structured recipient, summary, greeting and other recognized mentions. They can recur across independent records. The first pass excludes names already present in the source. Verify mode recognizes the reserved aliases using the recorded candidate checksum. A renamed, reordered or edited candidate is a new input.",
        "- The raw input is read in place. Held records are retrieved by their original line number. No raw private quarantine copy or reversible name map is exported.",
        "", "Run with Python and pandas installed. Keep the rule file next to the script. Use a fresh output folder for a new run.",
        "", "```sh","python3 clean_dataset.py dry-run INPUT.jsonl --out review","python3 clean_dataset.py apply INPUT.jsonl --out review","python3 clean_dataset.py verify review/cleaned_candidate.jsonl --out review","```",""]
    return "\n".join(lines)

def samples(rows,rules,aliases):
    eligible=[r for r in rows if not r.hold and not r.flags]
    intact=[r for r in eligible if all(safe_excerpt(t,rules,aliases)==t for t in (r.reply,r.user["incoming_email"]["body"]))]
    if len(intact)>=rules["sample_size"]:eligible=intact
    eligible.sort(key=lambda r:(len(r.reply.split()),r.line))
    out=["# Clean candidate examples","","These are actual, unflagged candidate records selected across reply lengths. The excerpts use fictional names and mask unrecognized capitalized terms. Human approval is pending.",""]
    picks=[]
    for j in range(rules["sample_size"]):
        if not eligible:break
        i=round((j+1)*((len(eligible)-1)/(rules["sample_size"]+1)))
        if i not in picks:picks.append(i)
    for i in picks:
        r=eligible[i]
        out.extend([f"## Source line {r.line}","",f"**Incoming email**  \n{safe_excerpt(r.user['incoming_email']['body'],rules,aliases)}","",f"**Candidate reply**  \n{safe_excerpt(r.reply,rules,aliases)}",""])
    return "\n".join(out)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode",choices=["dry-run","apply","verify"])
    parser.add_argument("input",type=Path)
    parser.add_argument("--rules",type=Path,default=BASE/"cleaning_rules.json")
    parser.add_argument("--out",type=Path,required=True)
    a=parser.parse_args()
    if not a.rules.is_file():
        parser.error("Copy cleaning_rules.example.json to cleaning_rules.json and configure it locally, or use --rules.")
    src=a.input.resolve(strict=True);rules_path=a.rules.resolve(strict=True)
    out=a.out.resolve()
    dest={k:out/k for k in ["dry_run.json","cleaned_candidate.jsonl","review_queue.csv","cleaning_summary.md","clean_sample.md"]}
    candidate=dest["cleaned_candidate.jsonl"]
    reserved=set(dest.values())|{Path(__file__).resolve(),rules_path}
    if (src in reserved and not (a.mode=="verify" and src==candidate)) or any(p.is_symlink() for p in dest.values()):
        raise SystemExit("Choose separate input, rules and output paths.")
    out.mkdir(parents=True,exist_ok=True)
    rule_bytes=rules_path.read_bytes();rules=strict_json(rule_bytes);data=src.read_bytes()
    if not isinstance(rules.get("system_prompt"),str) or not rules["system_prompt"].strip():
        parser.error("Set system_prompt in your local rules file to the exact prompt used in your input.")
    plan_path=dest["dry_run.json"]
    prev=strict_json(plan_path.read_bytes()) if a.mode!="dry-run" else None
    if a.mode=="dry-run" and any(p.exists() for p in dest.values()):
        raise SystemExit("Use a fresh output folder for a new dry-run.")
    version_ids={"rules_sha256":sha(rule_bytes),"script_sha256":sha(Path(__file__).read_bytes())}
    if prev and any(prev[k]!=v for k,v in version_ids.items()):raise SystemExit("Rules or cleaner changed since dry-run.")
    if a.mode=="verify":
        if not data and prev["candidate_records"]==0 and sha(data)==prev["candidate_sha256"]:
            print("Verified empty candidate. All source records were held.");return
        if sha(data)!=prev["candidate_sha256"]:raise SystemExit("Candidate digest differs from the dry-run.")
        rows,_,_,_,_=run(data,rules,prior=prev)
        rebuilt=b"".join(r.serialized for r in rows)
        if rebuilt!=data or any(r.hold or +r.edits for r in rows):raise SystemExit("Second pass differs from the candidate.")
        print(f"Verified {len(rows)} lines. Second pass produced identical bytes and zero edits.");return
    if prev and sha(data)!=prev["source_sha256"]:raise SystemExit("Source digest differs from the dry-run.")
    rows,pool,bounds,priv,native=run(data,rules)
    content=b"".join(r.serialized for r in rows)
    lines=[r.line for r in rows if not r.hold]
    queue=report_rows(rows,rules,pool)
    csv=queue.to_csv(index=False,lineterminator="\n")
    plan={**version_ids,"source_sha256":sha(data),"candidate_sha256":sha(content),"source_lines":len(rows),"candidate_records":len(lines),"held":len(rows)-len(lines),"review_queue_records":len(queue),"review_csv_sha256":sha(csv.encode()),"pool":pool,"length_bounds":bounds,"lines":lines,"native_names":native,"presidio":priv.status}
    if src.read_bytes()!=data:raise SystemExit("Input changed during processing.")
    if a.mode=="dry-run":
        write(plan_path,json.dumps(plan,indent=2)+"\n")
        print(f"Dry-run: {len(rows)} source lines, {len(lines)} eligible, {len(queue)} review rows; no candidate written.");return
    if plan!=prev:raise SystemExit("Apply differs from dry-run. Use a new output folder to investigate.")
    if content:
        second,*_=run(content,rules,prior=plan)
        if b"".join(r.serialized for r in second)!=content or any(r.hold or +r.edits for r in second):
            raise SystemExit("Second pass differs at source lines "+str([r.line for r in second if r.hold or +r.edits][:30]))
    if src.read_bytes()!=data:raise SystemExit("Source changed during verification.")
    verified=f"Second full candidate pass reproduced {len(lines)} records byte for byte with zero edits."
    write(dest["review_queue.csv"],csv)
    write(dest["clean_sample.md"],samples(rows,rules,pool))
    write(dest["cleaning_summary.md"],summary(rows,plan,priv,native,rules,sha(content),queue,verified))
    write(candidate,content)
    if sha(candidate.read_bytes())!=plan["candidate_sha256"]:raise SystemExit("Written file hash differs.")
    print(f"Applied and verified {len(lines)} candidate records; {len(queue)} review rows.")
if __name__=="__main__": main()
