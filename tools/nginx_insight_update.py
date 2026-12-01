#!/usr/bin/env python3
"""Offline nginx discovery/proposal only. Never writes source config or runs nginx/systemctl."""
import argparse
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import sys

ROUTE='/api/v1/review-insights/chat/answers'
MARKET_ROUTE='/api/v1/market-insights/chat/answers'
ROUTES=(ROUTE,MARKET_ROUTE)
SERVER='211.188.50.108'
FRONTEND='/opt/youtopia-app/current/frontend'


@dataclass(frozen=True)
class Token:
    value: str
    start: int
    end: int


@dataclass
class Node:
    words: list
    start: int
    end: int
    children: list | None = None
    body_start: int | None = None
    body_end: int | None = None


def require(condition, code):
    if not condition: raise ValueError(code)


def sha(data):
    return hashlib.sha256(data if isinstance(data,bytes) else data.encode('utf-8')).hexdigest()


def tokens(text):
    result=[];i=0
    while i<len(text):
        if text[i].isspace(): i+=1;continue
        if text[i]=='#':
            end=text.find('\n',i);i=len(text) if end<0 else end+1;continue
        start=i
        if text[i] in '{};': result.append(Token(text[i],i,i+1));i+=1;continue
        value=[];quote=None
        while i<len(text):
            c=text[i]
            if quote:
                if c=='\\':
                    require(i+1<len(text),'INCOMPLETE_NGINX_ESCAPE');value.append(text[i+1]);i+=2;continue
                if c==quote: quote=None;i+=1;continue
                value.append(c);i+=1;continue
            if c in "\"'": quote=c;i+=1;continue
            if c=='\\':
                require(i+1<len(text),'INCOMPLETE_NGINX_ESCAPE');value.append(text[i+1]);i+=2;continue
            if c=='$' and text[i:i+2]=='${':
                end=text.find('}',i+2);require(end>=0,'INCOMPLETE_NGINX_VARIABLE');value.append(text[i:end+1]);i=end+1;continue
            if c.isspace() or c in '{};#': break
            value.append(c);i+=1
        require(quote is None and i>start,'UNSUPPORTED_NGINX_TOKEN')
        result.append(Token(''.join(value),start,i))
    return result


def parse(text):
    stream=tokens(text);position=0
    def block(nested=False):
        nonlocal position
        nodes=[]
        while position<len(stream):
            if stream[position].value=='}':
                require(nested,'UNEXPECTED_NGINX_CLOSE');return nodes
            words=[]
            while position<len(stream) and stream[position].value not in ('{','}',';'):
                words.append(stream[position]);position+=1
            require(words and position<len(stream),'INCOMPLETE_NGINX_DIRECTIVE')
            marker=stream[position];position+=1
            if marker.value==';': nodes.append(Node(words,words[0].start,marker.end));continue
            require(marker.value=='{','UNEXPECTED_NGINX_CLOSE')
            children=block(True)
            require(position<len(stream) and stream[position].value=='}','INCOMPLETE_NGINX_BLOCK')
            closing=stream[position];position+=1
            nodes.append(Node(words,words[0].start,closing.end,children,marker.end,closing.start))
        require(not nested,'INCOMPLETE_NGINX_BLOCK');return nodes
    return block()


def walk(nodes):
    for node in nodes:
        yield node
        if node.children is not None: yield from walk(node.children)


def values(node): return [token.value for token in node.words]


def directives(node,name):
    return [child for child in node.children or [] if child.children is None and child.words[0].value==name]


def target_server(text,server_name):
    candidates=[]
    for node in walk(parse(text)):
        if values(node)!=['server'] or node.children is None: continue
        names=directives(node,'server_name');roots=directives(node,'root');listeners=directives(node,'listen')
        if (any(server_name in values(item)[1:] for item in names)
                and len(roots)==1 and values(roots[0])==['root',FRONTEND]
                and any(values(item)[1].split(':')[-1]=='443' and 'ssl' in values(item)[2:] for item in listeners if len(values(item))>=2)):
            candidates.append(node)
    require(len(candidates)==1,'EXACTLY_ONE_MATCHING_HTTPS_SERVER_REQUIRED');return candidates[0]


def api_location(server):
    require(not directives(server,'include'),'SERVER_INCLUDES_REQUIRE_MANUAL_REVIEW')
    for sibling in server.children:
        parts=values(sibling)
        if sibling.children is None or not parts or parts[0]!='location':continue
        require(len(parts)>=2 and parts[1] not in ('~','~*'),'REGEX_LOCATIONS_REQUIRE_MANUAL_REVIEW')
        prefix=parts[2] if parts[1]=='^~' and len(parts)==3 else parts[1]
        if parts[1]!='=':
            require(not any(route.startswith(prefix) and len(prefix)>len('/api/') for route in ROUTES),'MORE_SPECIFIC_INSIGHT_PREFIX_REQUIRES_MANUAL_REVIEW')
    locations=[node for node in server.children if node.children is not None and values(node) in (['location','/api/'],['location','^~','/api/'])]
    require(len(locations)==1,'EXACTLY_ONE_API_PREFIX_REQUIRED');node=locations[0]
    require(all(child.children is None for child in node.children),'NESTED_API_LOGIC_REQUIRES_MANUAL_REVIEW')
    require(not any(values(child)[0] in ('include','rewrite','return','try_files','alias') for child in node.children),'DYNAMIC_API_LOGIC_REQUIRES_MANUAL_REVIEW')
    upstream=directives(node,'proxy_pass')
    require(len(upstream)==1 and values(upstream[0])==['proxy_pass','http://127.0.0.1:8080'],'EXPECTED_UNCHANGED_UPSTREAM_REQUIRED')
    timeout=directives(node,'proxy_read_timeout')
    require(len(timeout)==1 and values(timeout[0]) in (['proxy_read_timeout','15s'],['proxy_read_timeout','15']),'EXPECTED_COMMON_15_SECOND_TIMEOUT_REQUIRED')
    require(len(directives(node,'proxy_next_upstream'))<=1,'DUPLICATE_RETRY_DIRECTIVE')
    headers={values(item)[1] for item in directives(node,'proxy_set_header') if len(values(item))>=3}
    require({'Host','X-Forwarded-Host','X-Forwarded-Proto','X-Forwarded-For'}<=headers,'EXPECTED_FORWARD_HEADERS_REQUIRED')
    require(any(values(item)==['proxy_no_cache','1'] for item in directives(node,'proxy_no_cache'))
        and any(values(item)[1:]==['Cache-Control','no-store','always'] for item in directives(node,'add_header')),'EXPECTED_NO_STORE_CACHE_POLICY_REQUIRED')
    return node


def discover_dump(text,server_name=SERVER):
    require(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.-]*',server_name) is not None,'INVALID_SERVER_NAME')
    sections=list(re.finditer(r'(?m)^# configuration file (/[^\r\n]+):\r?$',text));require(sections,'NGINX_DUMP_FILE_HEADERS_REQUIRED')
    matches=[]
    for index,section in enumerate(sections):
        begin=section.end();end=sections[index+1].start() if index+1<len(sections) else len(text)
        content=text[begin:end].lstrip('\r\n')
        # nginx diagnostics belong to stderr; a capture mixing them is not a config source.
        require(not re.search(r'(?m)^nginx:',content),'CAPTURE_STDOUT_ONLY_WITHOUT_DIAGNOSTICS')
        nodes=parse(content)
        for node in walk(nodes):
            if values(node)!=['server'] or node.children is None:continue
            names=directives(node,'server_name');roots=directives(node,'root');listen=directives(node,'listen')
            if (any(server_name in values(value)[1:] for value in names) and len(roots)==1 and values(roots[0])==['root',FRONTEND]
                and any(values(value)[1].split(':')[-1]=='443' and 'ssl' in values(value)[2:] for value in listen if len(values(value))>=2)):
                api=api_location(node);matches.append({'configuration_file':section.group(1),'server_block_sha256':sha(content[node.start:node.end]),'api_block_sha256':sha(content[api.start:api.end])})
    require(len(matches)==1,'EXACTLY_ONE_DISCOVERED_HTTPS_SITE_REQUIRED')
    return {'status':'DISCOVERED_FROM_CAPTURE','server_name':server_name,'frontend_root':FRONTEND,
        'nginx_dump_sha256':sha(text),**matches[0],'source_changed':False,'nginx_executed':False}


def proposal_text(text,server_name=SERVER):
    server=target_server(text,server_name);api=api_location(server)
    added=[];preserved=[];original_exact={}
    for route in ROUTES:
        existing=[node for node in server.children if node.children is not None and values(node)==['location','=',route]]
        require(len(existing)<=1,'DUPLICATE_EXACT_INSIGHT_ROUTE_REQUIRES_MANUAL_REVIEW')
        if not existing:
            added.append(route);continue
        exact=existing[0]
        require(all(child.children is None for child in exact.children)
            and not any(values(child)[0] in ('include','rewrite','return','try_files','alias') for child in exact.children),
            'EXISTING_EXACT_INSIGHT_LOGIC_REQUIRES_MANUAL_REVIEW')
        require(len(directives(exact,'proxy_pass'))==1
            and values(directives(exact,'proxy_pass')[0])==['proxy_pass','http://127.0.0.1:8080']
            and len(directives(exact,'proxy_read_timeout'))==1
            and values(directives(exact,'proxy_read_timeout')[0]) in (['proxy_read_timeout','40s'],['proxy_read_timeout','40'])
            and len(directives(exact,'proxy_next_upstream'))==1
            and values(directives(exact,'proxy_next_upstream')[0])==['proxy_next_upstream','off'],
            'EXISTING_EXACT_INSIGHT_BOUNDS_REQUIRE_MANUAL_REVIEW')
        headers={values(item)[1] for item in directives(exact,'proxy_set_header') if len(values(item))>=3}
        require({'Host','X-Forwarded-Host','X-Forwarded-Proto','X-Forwarded-For'}<=headers
            and any(values(item)==['proxy_no_cache','1'] for item in directives(exact,'proxy_no_cache'))
            and any(values(item)[1:]==['Cache-Control','no-store','always'] for item in directives(exact,'add_header')),
            'EXISTING_EXACT_INSIGHT_FORWARDING_REQUIRES_MANUAL_REVIEW')
        preserved.append(route);original_exact[route]=text[exact.start:exact.end]
    require(added,'EXACT_INSIGHT_ROUTE_ALREADY_EXISTS_REVIEW_IN_PLACE')
    line=text.rfind('\n',0,api.start)+1;indent=text[line:api.start];require(not indent.strip(),'API_LOCATION_MUST_BEGIN_ON_OWN_LINE')
    inner=text[api.body_start:api.body_end];changes=[]
    read=directives(api,'proxy_read_timeout')[0];changes.append((read.words[1].start-api.body_start,read.words[-1].end-api.body_start,'40s'))
    retry=directives(api,'proxy_next_upstream')
    if retry:
        node=retry[0];require(len(node.words)>=2,'INVALID_RETRY_DIRECTIVE');changes.append((node.words[1].start-api.body_start,node.words[-1].end-api.body_start,'off'))
    for start,end,value in sorted(changes,reverse=True): inner=inner[:start]+value+inner[end:]
    if not retry:
        child=api.children[0];child_indent=text[text.rfind('\n',0,child.start)+1:child.start]
        require(not child_indent.strip() and len(child_indent)>len(indent),'API_DIRECTIVE_INDENTATION_REQUIRED')
        inner=inner.rstrip()+'\n'+child_indent+'proxy_next_upstream off;\n'+indent
    inserted=''.join('\n'+indent+'location = '+route+' {'+inner+'}' for route in added)
    result=text[:api.end]+inserted+text[api.end:]
    # Structural post-check: the old prefix is byte-identical; only the inserted exact route has new bounds.
    updated=target_server(result,server_name);old=api_location(updated)
    require(result[old.start:old.end]==text[api.start:api.end],'COMMON_API_BLOCK_CHANGED')
    for route in ROUTES:
        exact=[node for node in updated.children if values(node)==['location','=',route]]
        require(len(exact)==1 and values(directives(exact[0],'proxy_read_timeout')[0]) in (['proxy_read_timeout','40s'],['proxy_read_timeout','40'])
            and values(directives(exact[0],'proxy_next_upstream')[0])==['proxy_next_upstream','off'],'EXACT_ROUTE_POSTCHECK_FAILED')
        if route in original_exact:require(result[exact[0].start:exact[0].end]==original_exact[route],'EXISTING_EXACT_INSIGHT_ROUTE_CHANGED')
    return result,{'route':added[0],'routes':list(ROUTES),'added_routes':added,'preserved_existing_routes':preserved,'old_api_block_sha256':sha(text[api.start:api.end]),
        'inserted_block_sha256':sha(inserted),'proxy_read_timeout':'40s','proxy_next_upstream':'off',
        'common_api_block_changed':False,'other_original_bytes_changed':False}


def plan(config_file,expected_sha256,output_dir,server_name=SERVER):
    require(re.fullmatch(r'[0-9a-f]{64}',expected_sha256) is not None,'EXPECTED_CONFIG_SHA256_REQUIRED')
    path=Path(config_file);require(path.is_absolute() and path.is_file(),'EXPLICIT_ABSOLUTE_SITE_FILE_REQUIRED')
    resolved=path.resolve();data=resolved.read_bytes();require(sha(data)==expected_sha256,'SOURCE_CONFIG_SHA256_CHANGED')
    text=data.decode('utf-8');proposed,change=proposal_text(text,server_name)
    out=Path(output_dir).absolute();require(not out.exists() and not out.is_symlink(),'NEW_PRIVATE_OUTPUT_DIRECTORY_REQUIRED')
    require(not out.is_relative_to('/etc/nginx') and not any(parent.is_symlink() for parent in out.parents),'OUTPUT_MUST_BE_OUTSIDE_NGINX_AND_SYMLINKS')
    out.mkdir(mode=0o700)
    target=out/'nginx-site.proposed.conf'
    fd=os.open(target,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'wb') as stream:stream.write(proposed.encode('utf-8'))
    report={'schema':'youtopia-nginx-insight-update-plan-v1','status':'PROPOSAL_ONLY',
        'configuration_file':str(path),'resolved_configuration_file':str(resolved),'source_sha256':expected_sha256,
        'proposal_sha256':sha(proposed),'server_name':server_name,'frontend_root':FRONTEND,**change,
        'source_changed':False,'nginx_syntax_check_performed':False,'reload_performed':False,
        'requires_review':['Preserve a protected original and verify its current hash before any installation.',
            'Only an operator can install the reviewed proposal, run nginx -t, and decide whether to reload.',
            'This plan does not verify production HTTPS, application health, provider access or billed calls.']}
    fd=os.open(out/'plan.json',os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'w',encoding='utf-8') as stream:json.dump(report,stream,ensure_ascii=False,indent=2);stream.write('\n')
    require(resolved.read_bytes()==data,'SOURCE_CONFIG_CHANGED_DURING_PLANNING')
    return report


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__);commands=parser.add_subparsers(dest='command',required=True)
    discovery=commands.add_parser('discover');group=discovery.add_mutually_exclusive_group(required=True);group.add_argument('--dump',type=Path);group.add_argument('--stdin',action='store_true')
    discovery.add_argument('--server-name',default=SERVER)
    create=commands.add_parser('plan');create.add_argument('--config',type=Path,required=True);create.add_argument('--expected-sha256',required=True);create.add_argument('--output-dir',type=Path,required=True);create.add_argument('--server-name',default=SERVER)
    args=parser.parse_args(argv)
    if args.command=='discover':result=discover_dump(sys.stdin.read() if args.stdin else args.dump.read_text(encoding='utf-8'),args.server_name)
    else:result=plan(args.config,args.expected_sha256,args.output_dir,args.server_name)
    print(json.dumps(result,ensure_ascii=False,indent=2));return 0


if __name__=='__main__':
    try:raise SystemExit(main())
    except (ValueError,OSError,UnicodeError):raise SystemExit('NGINX_INSIGHT_PLAN_BLOCKED; source contents suppressed') from None
