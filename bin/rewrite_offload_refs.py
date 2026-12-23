#!/usr/bin/env python3
"""Rewrite derived-type member references in offloaded loops as associate names.

amdflang maps a whole derived type, member by member, each time an offloaded loop names one of its
members (``G%mask2dT(i,j)``).  This tool copies a source tree and, in the copy, wraps each
``do concurrent`` loop and each ``!$omp target`` loop in an ``associate`` construct so that the loop
names plain arrays and scalars instead::

    associate (G_mask2dT => G%mask2dT, CS_coef => CS%coef)
    do concurrent (j=js:je, i=is:ie)
      h(i,j) = h(i,j) + CS_coef * G_mask2dT(i,j)
    enddo
    end associate

The committed source is never changed: the build is pointed at the copy.  See
docs/rewrite_offload_refs.md for the rules, the options and the report.

Runs on Python 3.6 or later with the standard library only.
"""

from __future__ import print_function

import argparse
import bisect
import fnmatch
import json
import os
import re
import sys
import zlib

# ----------------------------------------------------------------------------------------------
# Lexing: free-form Fortran into statements whose tokens keep their offset in the file
# ----------------------------------------------------------------------------------------------

ID, NUM, STR, OP = 'id', 'num', 'str', 'op'

_TOKEN_RE = re.compile(r'''
    (?P<id>[A-Za-z_][A-Za-z0-9_]*)
  | (?P<num>(?:\d+\.(?![A-Za-z]+\.)\d*|\.\d+|\d+)(?:[eEdD][+-]?\d+)?(?:_[A-Za-z0-9_]+)?)
  | (?P<dot>\.[A-Za-z]+\.)
  | (?P<op>=>|::|\*\*|//|==|/=|<=|>=|[-+*/=<>(),:%\[\]])
''', re.X)

_OMP_RE = re.compile(r'\s*!\$omp(?P<cont>&?)', re.I)
_CPP_IF = re.compile(r'\s*#\s*(if|ifdef|ifndef)\b')
_CPP_ELSE = re.compile(r'\s*#\s*(else|elif)\b')
_CPP_ENDIF = re.compile(r'\s*#\s*endif\b')


class Tok(object):
    """One token: kind, text, lower-case text and offset in the file."""
    __slots__ = ('k', 's', 'l', 'pos')

    def __init__(self, k, s, pos):
        self.k = k
        self.s = s
        self.l = s.lower()
        self.pos = pos

    @property
    def end(self):
        return self.pos + len(self.s)

    def __repr__(self):
        return 'Tok(%s,%r,%d)' % (self.k, self.s, self.pos)


class Stmt(object):
    """One statement (or one OpenMP directive, with its continuation lines)."""
    __slots__ = ('toks', 'omp', 'kind', 'info', 'idx', 'cpp_depth', 'cpp_id')

    def __init__(self, toks, omp):
        self.toks = toks
        self.omp = omp          # True for an !$omp directive
        self.kind = None
        self.info = {}
        self.idx = -1
        self.cpp_depth = 0      # nesting depth of #if blocks around the statement
        self.cpp_id = 0         # identifies the #if branch the statement sits in

    @property
    def pos(self):
        return self.toks[0].pos

    @property
    def end(self):
        return self.toks[-1].end

    def words(self):
        return [t.l for t in self.toks]


class LexError(Exception):
    pass


class Source(object):
    """The text of one file, split into statements."""

    def __init__(self, text, path='<text>'):
        self.text = text
        self.path = path
        self.line_starts = [0]
        for m in re.finditer('\n', text):
            self.line_starts.append(m.end())
        self.stmts = []
        self.omp_starts = {}    # offset of each directive's first token -> offset of its '!$omp'
        self._quote = None      # the quote character of a character literal left open by a line
        self._lex()
        for i, s in enumerate(self.stmts):
            s.idx = i

    # -- positions ---------------------------------------------------------------------------
    def line_of(self, pos):
        """1-based line number of an offset."""
        return bisect.bisect_right(self.line_starts, pos)

    def col_of(self, pos):
        """1-based column of an offset."""
        return pos - self.line_starts[self.line_of(pos) - 1] + 1

    def line_start(self, pos):
        return self.line_starts[self.line_of(pos) - 1]

    def line_end(self, pos):
        """Offset of the newline ending the line that holds pos (or of the end of the text)."""
        i = self.line_of(pos)
        return self.line_starts[i] - 1 if i < len(self.line_starts) else len(self.text)

    # -- lexing ------------------------------------------------------------------------------
    def _lex(self):
        text = self.text
        cur = []            # tokens of the statement being built
        cur_omp = False
        cont = False        # the current statement continues on the next line
        self.cpp_open = {}  # id of a branch -> (offset of its #if line, id of the branch around it)
        cpp_stack = []      # ids of the open #if branches
        cpp_next = [0]
        in_cpp_cont = False

        def flush():
            if cur:
                s = Stmt(list(cur), cur_omp)
                s.cpp_depth = len(cpp_stack)
                s.cpp_id = cpp_stack[-1] if cpp_stack else 0
                self.stmts.append(s)
                del cur[:]

        nlines = len(self.line_starts)
        for li in range(nlines):
            a = self.line_starts[li]
            b = self.line_starts[li + 1] if li + 1 < nlines else len(text)
            line = text[a:b].rstrip('\n').rstrip('\r')
            if in_cpp_cont:
                in_cpp_cont = line.endswith('\\')
                continue
            stripped = line.lstrip()
            if stripped.startswith('#'):
                # A preprocessor line.  It does not end a continued statement.
                in_cpp_cont = line.endswith('\\')
                if _CPP_IF.match(line):
                    cpp_next[0] += 1
                    self.cpp_open[cpp_next[0]] = (a, cpp_stack[-1] if cpp_stack else 0)
                    cpp_stack.append(cpp_next[0])
                elif _CPP_ELSE.match(line):
                    if cpp_stack:
                        cpp_next[0] += 1
                        self.cpp_open[cpp_next[0]] = self.cpp_open[cpp_stack[-1]]
                        cpp_stack[-1] = cpp_next[0]
                elif _CPP_ENDIF.match(line):
                    if cpp_stack:
                        cpp_stack.pop()
                continue
            m = _OMP_RE.match(line)
            if m:
                # An OpenMP directive line: its own statement, continued by a trailing '&'.
                if cur and not cur_omp:
                    if cont:
                        raise LexError('%s:%d: OpenMP directive inside a continued statement'
                                       % (self.path, li + 1))
                    flush()
                if cur and cur_omp and not cont:
                    flush()
                first = not cur
                cur_omp = True
                i = m.end()
                n0 = len(cur)
                i, cont = self._lex_line(line, i, a, cur, li, omp=True)
                if first and len(cur) > n0:
                    self.omp_starts[cur[0].pos] = a + line.lower().index('!$omp')
                if not cont:
                    flush()
                    cur_omp = False
                continue
            if not stripped or stripped.startswith('!'):
                continue            # blank or comment line; a continued statement carries on
            if cur and cur_omp:
                flush()
                cur_omp = False
                cont = False
            i = len(line) - len(stripped)
            if cont and stripped.startswith('&'):
                i += 1
            if not cont:
                flush()
            # A line can hold several statements separated by ';'
            while True:
                n0 = len(cur)
                i, state = self._lex_line(line, i, a, cur, li, omp=False)
                if state == ';':
                    flush()
                    continue
                cont = bool(state)
                if not cont:
                    flush()
                break
        flush()

    def _lex_string(self, line, j, base, out, li, quote, start=None):
        """Scan a character literal from line[j:] (start is the index of its opening quote, or
        None when it was opened on an earlier line).  Returns (index after it, closed)."""
        n = len(line)
        a = j if start is None else start
        while True:
            j = line.find(quote, j)
            if j < 0:
                if not line.rstrip().endswith('&'):
                    raise LexError('%s:%d: unterminated character literal' % (self.path, li + 1))
                out.append(Tok(STR, line[a:].rstrip(), base + a))
                self._quote = quote
                return n, False
            if j + 1 < n and line[j + 1] == quote:
                j += 2
                continue
            break
        out.append(Tok(STR, line[a:j + 1], base + a))
        self._quote = None
        return j + 1, True

    def _lex_line(self, line, i, base, out, li, omp):
        """Tokenise line[i:] into out.  Returns (index, state): state is ';' at a statement
        separator, True if the statement continues on the next line, else False."""
        n = len(line)
        if self._quote:
            # the rest of a character literal that was continued from the line before
            i, done = self._lex_string(line, i, base, out, li, self._quote)
            if not done:
                return n, True
        while i < n:
            c = line[i]
            if c in ' \t':
                i += 1
                continue
            if c == '!':
                return n, False
            if c == ';' and not omp:
                return i + 1, ';'
            if c == '&':
                rest = line[i + 1:].strip()
                if not rest or rest.startswith('!'):
                    return n, True
                i += 1          # a stray '&' (a leading continuation mark)
                continue
            if c in '\'"':
                i, done = self._lex_string(line, i + 1, base, out, li, c, start=i)
                if not done:
                    return n, True
                continue
            m = _TOKEN_RE.match(line, i)
            if not m:
                out.append(Tok(OP, c, base + i))
                i += 1
                continue
            kind = m.lastgroup
            if kind == 'dot':
                kind = OP
            out.append(Tok(kind, m.group(0), base + i))
            i = m.end()
        return n, False


# ----------------------------------------------------------------------------------------------
# Statement recognition
# ----------------------------------------------------------------------------------------------

TYPE_WORDS = ('integer', 'real', 'logical', 'character', 'complex', 'double', 'type', 'class')
PREFIX_WORDS = ('pure', 'elemental', 'recursive', 'impure', 'module', 'non_recursive')
# OpenMP directives that stand alone (no block and no loop follows them).
OMP_STANDALONE = ('target update', 'target enter data', 'target exit data', 'barrier', 'taskwait',
                  'taskyield', 'flush', 'declare', 'threadprivate', 'end', 'cancel', 'error',
                  'nothing', 'requires', 'allocate', 'section')
OMP_LOOP_WORDS = ('do', 'loop', 'distribute', 'simd', 'taskloop', 'for')


def match_paren(toks, i):
    """Index of the ')' matching the '(' at toks[i], or -1."""
    depth = 0
    for j in range(i, len(toks)):
        s = toks[j].s
        if s == '(' or s == '[':
            depth += 1
        elif s == ')' or s == ']':
            depth -= 1
            if depth == 0:
                return j
    return -1


def split_top(toks, sep=','):
    """Split a token list at separators that are outside parentheses."""
    parts, depth, cur = [], 0, []
    for t in toks:
        if t.s in '([' and t.k == OP:
            depth += 1
        elif t.s in ')]' and t.k == OP:
            depth -= 1
        if depth == 0 and t.k == OP and t.s == sep:
            parts.append(cur)
            cur = []
        else:
            cur.append(t)
    parts.append(cur)
    return parts


def top_index(toks, texts, start=0):
    """Index of the first token outside parentheses whose text is in texts, or -1."""
    depth = 0
    for j in range(start, len(toks)):
        t = toks[j]
        if t.k == OP:
            if t.s in '([':
                depth += 1
                continue
            if t.s in ')]':
                depth -= 1
                continue
            if depth == 0 and t.s in texts:
                return j
    return -1


def classify(st):
    """Set st.kind and st.info from the statement's leading tokens."""
    toks = st.toks
    w = [t.l for t in toks]
    info = st.info
    if st.omp:
        st.kind = 'omp'
        info['words'] = [t.l for t in toks if t.k == ID or t.s == '&']
        info['text'] = ' '.join(w)
        return
    n = len(toks)
    i0 = 0
    # a numeric statement label
    if toks[0].k == NUM and n > 1:
        i0 = 1
    # a construct name: "name : do ..."
    if n > i0 + 2 and toks[i0].k == ID and toks[i0 + 1].s == ':' and toks[i0 + 2].k == ID:
        info['label'] = toks[i0].l
        i0 += 2
    info['i0'] = i0
    k0 = w[i0]
    k1 = w[i0 + 1] if n > i0 + 1 else ''
    is_assign = _find_assign(toks, i0)
    if is_assign >= 0 and not (k0 in ('if', 'where', 'forall', 'do', 'else') and k1 == '('
                               and _paren_then_more(toks, i0 + 1)) and k0 != 'do':
        st.kind = 'assign'
        info['eq'] = is_assign
        return
    if k0 == 'do':
        if k1 == 'concurrent':
            st.kind = 'dc'
        else:
            st.kind = 'do'
            if n > i0 + 2 and toks[i0 + 1].k == ID and toks[i0 + 2].s == '=':
                info['var'] = k1
            elif n > i0 + 3 and toks[i0 + 1].k == NUM and toks[i0 + 3].s == '=':
                info['var'] = w[i0 + 2]     # "do 10 i=1,n"
                info['old_label'] = True
        return
    if k0 == 'enddo' or (k0 == 'end' and k1 == 'do'):
        st.kind = 'enddo'
        return
    if k0 == 'if' and k1 == '(':
        j = match_paren(toks, i0 + 1)
        info['cond'] = (i0 + 2, j)
        if j == n - 2 and w[n - 1] == 'then':
            st.kind = 'ifthen'
        else:
            st.kind = 'ifstmt'
            info['action'] = j + 1
        return
    if k0 == 'elseif' or (k0 == 'else' and k1 == 'if'):
        st.kind = 'elseif'
        p = i0 + (1 if k0 == 'elseif' else 2)
        info['cond'] = (p + 1, match_paren(toks, p))
        return
    if k0 == 'else' and k1 != 'where':
        st.kind = 'else'
        return
    if k0 == 'endif' or (k0 == 'end' and k1 == 'if'):
        st.kind = 'endif'
        return
    if k0 in ('select', 'selectcase', 'selecttype'):
        st.kind = 'select'
        return
    if k0 == 'case' or (k0 == 'type' and k1 == 'is') or (k0 == 'class' and k1 in ('is', 'default')):
        st.kind = 'case'
        return
    if k0 == 'endselect' or (k0 == 'end' and k1 == 'select'):
        st.kind = 'endselect'
        return
    if k0 == 'where' and k1 == '(':
        j = match_paren(toks, i0 + 1)
        if j == n - 1:
            st.kind = 'where'
        else:
            st.kind = 'wherestmt'
            info['cond'] = (i0 + 2, j)
            info['action'] = j + 1
        return
    if k0 == 'elsewhere' or (k0 == 'else' and k1 == 'where'):
        st.kind = 'elsewhere'
        return
    if k0 == 'endwhere' or (k0 == 'end' and k1 == 'where'):
        st.kind = 'endwhere'
        return
    if k0 == 'forall' and k1 == '(':
        j = match_paren(toks, i0 + 1)
        st.kind = 'forall' if j == n - 1 else 'forallstmt'
        return
    if k0 == 'endforall' or (k0 == 'end' and k1 == 'forall'):
        st.kind = 'endforall'
        return
    if k0 == 'associate' and k1 == '(':
        st.kind = 'associate'
        j = match_paren(toks, i0 + 1)
        names = []
        for part in split_top(toks[i0 + 2:j]):
            if len(part) >= 2 and part[1].s == '=>':
                names.append(part[0].l)
        info['names'] = names
        return
    if k0 == 'endassociate' or (k0 == 'end' and k1 == 'associate'):
        st.kind = 'endassociate'
        return
    if k0 == 'block' and n == i0 + 1:
        st.kind = 'block'
        return
    if k0 == 'endblock' or (k0 == 'end' and k1 == 'block'):
        st.kind = 'endblock'
        return
    if k0 == 'critical':
        st.kind = 'critical'
        return
    if k0 == 'endcritical' or (k0 == 'end' and k1 == 'critical'):
        st.kind = 'endcritical'
        return
    if k0 == 'contains' and n == i0 + 1:
        st.kind = 'contains'
        return
    if k0 in ('interface', 'abstract') and (k0 == 'interface' or k1 == 'interface'):
        st.kind = 'interface'
        return
    if k0 == 'endinterface' or (k0 == 'end' and k1 == 'interface'):
        st.kind = 'endinterface'
        return
    if k0 == 'end' or (k0.startswith('end') and k0[3:] in
                       ('subroutine', 'function', 'procedure', 'module', 'program', 'type', 'submodule')):
        what = k1 if k0 == 'end' else k0[3:]
        if what == 'type':
            st.kind = 'endtype'
        elif what in ('subroutine', 'function', 'procedure', ''):
            st.kind = 'endproc'
        elif what in ('module', 'program', 'submodule'):
            st.kind = 'endunit'
        else:
            st.kind = 'other'
        return
    if k0 in ('module', 'submodule', 'program') and k1 not in ('procedure', 'subroutine', 'function',
                                                             'pure', 'elemental', 'recursive'):
        st.kind = 'unit'
        info['name'] = w[-1] if k0 == 'submodule' else k1
        if k0 == 'submodule' and k1 == '(':
            # "submodule (ancestor[:parent]) name": the unit whose scope this one extends
            inner = [t.l for t in toks[i0 + 2:match_paren(toks, i0 + 1)] if t.k == ID]
            info['parent'] = inner[-1] if inner else None
        return
    if k0 == 'module' and k1 == 'procedure' and n == i0 + 3 and toks[i0 + 2].k == ID:
        # the body of a separate module procedure (in a submodule), or one name in a generic
        # interface: Unit._parse tells them apart by where the statement stands
        st.kind = 'mproc'
        info['name'] = w[i0 + 2]
        return
    # subroutine or function statement, with any prefixes
    j = i0
    while j < n and toks[j].k == ID and w[j] in PREFIX_WORDS:
        j += 1
    if j < n and w[j] == 'subroutine' and j + 1 < n:
        st.kind = 'proc'
        info['name'] = w[j + 1]
        info['args'] = _dummy_args(toks, j + 2)
        info['pure'] = ('pure' in w[i0:j] or 'elemental' in w[i0:j]) and 'impure' not in w[i0:j]
        return
    fpos = -1
    if '::' not in w:
        depth = 0
        for p in range(i0, n):
            if toks[p].k == OP and toks[p].s in '([':
                depth += 1
            elif toks[p].k == OP and toks[p].s in ')]':
                depth -= 1
            elif depth == 0 and w[p] == 'function' and p + 2 < n and toks[p + 1].k == ID \
                    and toks[p + 2].s == '(':
                fpos = p
                break
    if fpos >= 0 and (fpos == i0 or w[i0] in PREFIX_WORDS or w[i0] in TYPE_WORDS):
        st.kind = 'proc'
        info['name'] = w[fpos + 1]
        info['args'] = _dummy_args(toks, fpos + 2)
        info['function'] = True
        info['pure'] = ('pure' in w[i0:fpos] or 'elemental' in w[i0:fpos]) and 'impure' not in w[i0:fpos]
        res = [p for p in range(fpos, n) if w[p] == 'result']
        info['result'] = w[res[0] + 2] if res and res[0] + 2 < n else w[fpos + 1]
        if fpos > i0:
            info['ftype'] = (i0, fpos)
        return
    if k0 == 'type' and k1 != '(':
        st.kind = 'typedef'
        dc = top_index(toks, ('::',), i0)
        info['name'] = w[dc + 1] if dc >= 0 else w[n - 1]
        ext = [p for p in range(i0, n) if w[p] == 'extends']
        if ext and ext[0] + 2 < n:
            info['extends'] = w[ext[0] + 2]
        return
    if k0 in TYPE_WORDS or k0 == 'procedure':
        st.kind = 'decl'
        return
    if k0 == 'call':
        st.kind = 'call'
        return
    if k0 == 'use':
        st.kind = 'use'
        return
    st.kind = 'other'


def _paren_then_more(toks, i):
    """True if toks[i] is '(' and its matching ')' is not followed by '=' (so "if (..) x = y")."""
    j = match_paren(toks, i)
    return j >= 0 and not (j + 1 < len(toks) and toks[j + 1].s in ('=', '=>', '%'))


def _find_assign(toks, i0):
    """Index of the '=' or '=>' of an assignment statement, or -1."""
    j = top_index(toks, ('=', '=>'), i0)
    if j <= i0:
        return -1
    if toks[i0].k != ID:
        return -1
    # the left-hand side must be a designator: names, %, and parenthesised lists only
    depth = 0
    for t in toks[i0:j]:
        if t.k == OP and t.s in '([':
            depth += 1
        elif t.k == OP and t.s in ')]':
            depth -= 1
        elif depth == 0 and not (t.k == ID or t.s == '%'):
            return -1
    return j


def _dummy_args(toks, i):
    if i < len(toks) and toks[i].s == '(':
        j = match_paren(toks, i)
        return [t.l for t in toks[i + 1:j] if t.k == ID]
    return []


class Decl(object):
    """What a declaration says about one entity."""
    __slots__ = ('name', 'spec', 'tname', 'rank', 'allocatable', 'pointer', 'optional', 'kindsel',
                 'parameter', 'proc', 'read_only', 'macro')

    def __init__(self, name):
        self.name = name
        self.spec = ''          # real, integer, logical, character, complex, type, class, procedure
        self.tname = None       # derived type name for type(...) and class(...)
        self.rank = 0
        self.allocatable = False
        self.pointer = False
        self.optional = False
        self.parameter = False
        self.kindsel = ''       # the kind or length selector, as written
        self.proc = False
        self.read_only = False  # a dummy argument with intent(in) or value
        self.macro = False      # allocatable or pointer only through ALLOCABLE_ or PTR_: in a
        #                         static-memory build it is an ordinary array, and allocated() or
        #                         associated() of it does not compile

    @property
    def soft(self):
        """True if the entity may be absent at run time."""
        return self.allocatable or self.pointer or self.optional

    def same_shape(self, other):
        return (self.spec == other.spec and self.tname == other.tname and self.rank == other.rank
                and self.kindsel == other.kindsel)

    def as_dict(self):
        if self.spec in ('type', 'class'):
            dt = '%s(%s)' % (self.spec, self.tname)
        else:
            dt = self.spec
        return {'decl_type': dt, 'rank': self.rank, 'allocatable': self.allocatable,
                'pointer': self.pointer}


def parse_decl(st):
    """Entities declared by a type declaration statement, as a list of Decl."""
    toks = st.toks
    i0 = st.info.get('i0', 0)
    w = [t.l for t in toks]
    n = len(toks)
    spec = w[i0]
    i = i0 + 1
    tname = None
    kindsel = ''
    if spec == 'double':
        spec = 'real'
        kindsel = 'double'
        i += 1
    if spec == 'procedure':
        if i < n and toks[i].s == '(':
            i = match_paren(toks, i) + 1
    elif i < n and toks[i].s == '(':
        j = match_paren(toks, i)
        if spec in ('type', 'class'):
            tname = w[i + 1] if j > i + 1 else None
        else:
            kindsel = ''.join(t.l for t in toks[i + 1:j])
        i = j + 1
    elif i + 1 < n and toks[i].s == '*' and toks[i + 1].k == NUM:
        kindsel = '*' + toks[i + 1].s
        i += 2
    dc = top_index(toks, ('::',), i)
    attrs = toks[i:dc] if dc >= 0 else []
    ents = toks[dc + 1:] if dc >= 0 else toks[i:]
    rank = 0
    alloc = ptr = opt = param = ronly = macro = False
    aw = [t.l for t in attrs]
    for p, a in enumerate(aw):
        if a == 'value' or (a == 'intent' and aw[p + 1:p + 4] == ['(', 'in', ')']):
            ronly = True
        if a == 'dimension' and p + 1 < len(attrs) and attrs[p + 1].s == '(':
            q = match_paren(attrs, p + 1)
            rank = len(split_top(attrs[p + 2:q]))
        elif a in ('allocatable', 'allocable_'):
            alloc = True
            macro = macro or a == 'allocable_'
        elif a in ('pointer', 'ptr_'):
            ptr = True
            macro = macro or a == 'ptr_'
        elif a == 'optional':
            opt = True
        elif a == 'parameter':
            param = True
    out = []
    for part in split_top(ents):
        if not part or part[0].k != ID:
            continue
        d = Decl(part[0].l)
        d.spec, d.tname, d.kindsel = spec, tname, kindsel
        d.allocatable, d.pointer, d.optional, d.parameter = alloc, ptr, opt, param
        d.read_only = ronly
        d.macro = macro
        d.rank = rank
        d.proc = spec == 'procedure'
        if len(part) > 1 and part[1].s == '(':
            q = match_paren(part, 1)
            d.rank = len(split_top(part[2:q]))
        out.append(d)
    return out


class TypeDef(object):
    __slots__ = ('name', 'path', 'line', 'comps', 'extends', 'bound')

    def __init__(self, name, path, line):
        self.name = name
        self.path = path
        self.line = line
        self.comps = {}
        self.extends = None
        self.bound = set()


class Proc(object):
    """A subroutine or function: its statements and what it declares."""
    __slots__ = ('name', 'first', 'last', 'decls', 'host', 'names', 'assoc_names', 'last_decl',
                 'cpp_depth', 'args', 'pure', 'separate', 'iface')

    def __init__(self, name, first, host):
        self.name = name
        self.first = first
        self.last = first
        self.decls = {}
        self.host = host
        self.names = set()
        self.assoc_names = set()
        self.last_decl = None       # index of the last declaration statement of the procedure
        self.cpp_depth = 0
        self.args = []
        self.pure = False
        self.separate = False       # a "module procedure" body: its dummies are declared in the
        self.iface = None           # interface body of an ancestor module (set by TypeIndex.link)


class Unit(object):
    """A parsed source file."""

    def __init__(self, src):
        self.src = src
        self.types = []
        self.procs = []
        self.module_decls = {}
        self.module_names = set()
        self.name = None            # module, submodule or program name
        self.parent_name = None     # for a submodule: the unit it extends
        self.parent = None          # that unit, once TypeIndex.link has found it
        self.ifaces = {}            # interface bodies: name -> Proc holding the dummy declarations
        self.regions = None         # the offloaded constructs, once main() has found them
        self.memory_macros = re.search(r'(?m)^[ \t]*#[ \t]*include[ \t]*[<"]MOM_memory\.h[>"]',
                                       self.src.text) is not None
        self._parse()

    def _parse(self):
        stmts = self.src.stmts
        for st in stmts:
            classify(st)
        stack = []              # open procedures
        cur_type = None
        in_type_contains = False
        in_interface = 0
        block_depth = 0
        body = None             # the interface body being read
        for st in stmts:
            k = st.kind
            if k == 'interface':
                in_interface += 1
                continue
            if k == 'endinterface':
                in_interface = max(0, in_interface - 1)
                body = None
                continue
            if in_interface:
                # keep what interface bodies declare: a separate module procedure defined with
                # "module procedure" in a submodule takes its dummy arguments from here
                if k == 'proc':
                    body = Proc(st.info['name'], st.idx, None)
                    body.args = st.info.get('args', [])
                    body.pure = st.info.get('pure', False)
                    self.ifaces[body.name] = body
                elif k == 'endproc':
                    body = None
                elif body is not None:
                    if k == 'decl':
                        for d in parse_decl(st):
                            body.decls[d.name] = d
                    for t in st.toks:
                        if t.k == ID:
                            body.names.add(t.l)
                continue
            if k == 'unit' and self.name is None:
                self.name = st.info.get('name')
                self.parent_name = st.info.get('parent')
            if cur_type is not None:
                if k == 'endtype':
                    self.types.append(cur_type)
                    cur_type = None
                    in_type_contains = False
                elif k == 'contains':
                    in_type_contains = True
                elif in_type_contains:
                    w = st.words()
                    dc = top_index(st.toks, ('::',))
                    for part in split_top(st.toks[dc + 1:] if dc >= 0 else st.toks[1:]):
                        if part and part[0].k == ID:
                            cur_type.bound.add(part[0].l)
                elif k == 'decl':
                    for d in parse_decl(st):
                        cur_type.comps[d.name] = d
                continue
            if k == 'typedef':
                cur_type = TypeDef(st.info['name'], self.src.path, self.src.line_of(st.pos))
                cur_type.extends = st.info.get('extends')
                continue
            if k in ('proc', 'mproc'):
                p = Proc(st.info['name'], st.idx, stack[-1] if stack else None)
                p.cpp_depth = st.cpp_depth
                p.args = st.info.get('args', [])
                p.pure = st.info.get('pure', False)
                p.separate = k == 'mproc'
                self.procs.append(p)
                stack.append(p)
                if st.info.get('function') and 'ftype' in st.info:
                    # "real function f(x)": the result is declared by the prefix
                    a, b = st.info['ftype']
                    ft = [t for t in st.toks[a:b] if t.l not in PREFIX_WORDS]
                    if ft:
                        fake = Stmt(ft + [Tok(OP, '::', ft[-1].end), Tok(ID, st.info['result'], ft[-1].end)],
                                    False)
                        for d in parse_decl(fake):
                            p.decls[d.name] = d
                continue
            if k == 'endproc':
                if stack:
                    stack[-1].last = st.idx
                    stack.pop()
                continue
            if k == 'decl':
                target = stack[-1].decls if stack else self.module_decls
                for d in parse_decl(st):
                    target[d.name] = d
                if stack and st.cpp_depth == stack[-1].cpp_depth and not block_depth:
                    stack[-1].last_decl = st.idx
            elif k == 'block':
                block_depth += 1
            elif k == 'endblock':
                block_depth = max(0, block_depth - 1)
            if stack:
                p = stack[-1]
                for t in st.toks:
                    if t.k == ID:
                        p.names.add(t.l)
                if k == 'associate':
                    p.assoc_names.update(st.info['names'])
            else:
                for t in st.toks:
                    if t.k == ID:
                        self.module_names.add(t.l)

    def proc_at(self, idx):
        """The innermost procedure holding statement idx, or None."""
        best = None
        for p in self.procs:
            if p.first <= idx <= p.last and (best is None or p.first >= best.first):
                best = p
        return best

    def lookup(self, proc, name):
        """The declaration of a name as seen from a procedure, or None."""
        p = proc
        while p is not None:
            if name in p.decls:
                return p.decls[name]
            if p.iface is not None and name in p.iface.decls:
                return p.iface.decls[name]
            p = p.host
        u = self
        seen = set()
        while u is not None and id(u) not in seen:
            seen.add(id(u))
            if name in u.module_decls:
                return u.module_decls[name]
            u = u.parent        # a submodule sees what its ancestors declare
        return None

    def scope_names(self, proc):
        """Every name that appears in the scopes a procedure can see: its own and its hosts',
        its interface body's, and the specification parts of this unit and its ancestors."""
        out = set()
        p = proc
        while p is not None:
            out |= p.names
            if p.iface is not None:
                out |= p.iface.names
            p = p.host
        u = self
        seen = set()
        while u is not None and id(u) not in seen:
            seen.add(id(u))
            out |= u.module_names
            u = u.parent
        return out


class TypeIndex(object):
    """Every derived type defined in the tree."""

    def __init__(self):
        self.defs = {}
        self.picky = set()      # procedures with an allocatable or pointer dummy argument
        self.generics = {}      # generic name -> the specific procedures it names
        self.procs = {}         # name -> the procedures of that name
        self.units = {}         # module or submodule name -> its units (config_src may hold several)
        self.device_written = set()     # (type, scalar component) assigned in some offloaded construct

    def add_unit(self, unit):
        if unit.name:
            self.units.setdefault(unit.name, []).append(unit)
        for t in unit.types:
            self.defs.setdefault(t.name, []).append(t)
        for p in unit.procs:
            self.procs.setdefault(p.name, []).append(p)
            for a in p.args:
                d = p.decls.get(a)
                if d is not None and (d.allocatable or d.pointer):
                    self.picky.add(p.name)
        for name, body in unit.ifaces.items():
            if any(d.allocatable or d.pointer for d in (body.decls.get(a) for a in body.args)
                   if d is not None):
                self.picky.add(name)
        gen = None
        for st in unit.src.stmts:
            if st.kind == 'interface':
                gen = st.toks[1].l if len(st.toks) == 2 and st.toks[1].k == ID else None
            elif st.kind == 'endinterface':
                gen = None
            elif gen is not None and st.kind in ('other', 'decl', 'mproc'):
                w = [t.l for t in st.toks if t.k == ID]
                if w[:2] == ['module', 'procedure'] or w[:1] == ['procedure']:
                    self.generics.setdefault(gen, set()).update(w[1:])

    def link(self):
        """Join each submodule to the unit it extends, and each "module procedure" body to the
        interface body that declares its dummy arguments.  Call it once every unit is added."""
        for us in self.units.values():
            for u in us:
                if u.parent_name is None or u.parent is not None:
                    continue
                cands = self.units.get(u.parent_name, [])
                here = os.path.dirname(u.src.path)
                cands = sorted(cands, key=lambda c: (os.path.dirname(c.src.path) != here, c.src.path))
                u.parent = cands[0] if cands else None
        for us in self.units.values():
            for u in us:
                for p in u.procs:
                    if not p.separate or p.iface is not None:
                        continue
                    a = u.parent
                    seen = set()
                    while a is not None and id(a) not in seen:
                        seen.add(id(a))
                        if p.name in a.ifaces:
                            p.iface = a.ifaces[p.name]
                            p.args = p.iface.args
                            p.pure = p.iface.pure
                            break
                        a = a.parent

    def is_picky(self, name):
        """True if a call of this name may bind an argument to an allocatable or pointer dummy."""
        return name in self.picky or bool(self.generics.get(name, set()) & self.picky)

    def may_define(self, name, index, keyword):
        """False only if every procedure a call of this name can reach is in the tree and takes
        the argument at this position (or with this keyword) as intent(in) or by value."""
        cands = list(self.procs.get(name, []))
        for sp in self.generics.get(name, ()):
            cands.extend(self.procs.get(sp, []))
        if not cands:
            return True
        for p in cands:
            if keyword is not None:
                dummy = keyword
            elif index < len(p.args):
                dummy = p.args[index]
            else:
                return True
            d = p.decls.get(dummy)
            if d is None or not d.read_only:
                return True
        return False

    def candidates(self, name, path):
        """Definitions of a type name, the one in the same file first, then those under src/."""
        ds = self.defs.get(name, [])
        return sorted(ds, key=lambda d: (d.path != path, 'config_src' in d.path.split(os.sep), d.path))

    def component(self, tname, cname, path):
        """(Decl or None, status) for a component of a type.  status is 'ok', 'bound' for a
        type-bound procedure, 'notype' if the type is not in the tree, 'nocomp' if the type has
        no such component, or 'differs' if alternative definitions of the type disagree."""
        seen = set()
        cands = self.candidates(tname, path)
        if not cands:
            return None, 'notype'
        found = []
        bound = False
        for d in cands:
            t = d
            while t is not None and id(t) not in seen:
                seen.add(id(t))
                if cname in t.comps:
                    found.append(t.comps[cname])
                    break
                if cname in t.bound:
                    bound = True
                    break
                nxt = self.candidates(t.extends, t.path) if t.extends else []
                t = nxt[0] if nxt else None
        if not found:
            return None, ('bound' if bound else 'nocomp')
        first = found[0]
        for other in found[1:]:
            if not (first.same_shape(other) and first.allocatable == other.allocatable
                    and first.pointer == other.pointer):
                return first, 'differs'
        return first, 'ok'

    def as_json(self, root):
        out = {}
        for name in sorted(self.defs):
            out[name] = [{'file': os.path.relpath(d.path, root), 'line': d.line,
                          'components': dict((c, d.comps[c].as_dict()) for c in sorted(d.comps))}
                         for d in self.defs[name]]
        return out


# ----------------------------------------------------------------------------------------------
# Offloaded regions and the derived-type references in them
# ----------------------------------------------------------------------------------------------

class Ref(object):
    """One derived-type designator: base [(subs)] % name [(subs)] % name ..."""
    __slots__ = ('toks', 'parts', 'subs', 'stmt', 'context', 'defined', 'ev', 'inquiry',
                 'decls', 'base_decl', 'status', 'region', 'actual', 'cpp', 'callee')

    def __init__(self, toks, parts, subs, stmt):
        self.toks = toks            # tokens from the base name to the last component name
        self.parts = parts          # the name tokens
        self.subs = subs            # for each name, whether a parenthesised list follows it
        self.stmt = stmt
        self.context = 'body'       # body, bounds (do concurrent index limits), mask, directive
        self.defined = False
        self.ev = None              # what the reference proves about its members being present:
                                    # 'sure' (evaluated whenever the construct is reached), 'body'
                                    # (evaluated on every iteration) or None (under a condition)
        self.inquiry = False        # the argument of allocated(), associated() or present()
        self.decls = None           # the declaration of each component, when resolved
        self.base_decl = None
        self.status = None          # None until classified, then a reason or 'ok'
        self.region = None
        self.actual = False         # a whole actual argument of a call statement
        self.cpp = False            # inside a preprocessor conditional that the construct contains
        self.callee = None          # (procedure name token, position, keyword) when the reference
                                    # is by itself an actual argument

    @property
    def path(self):
        return tuple(t.l for t in self.parts)

    @property
    def pos(self):
        return self.toks[0].pos

    @property
    def end(self):
        return self.parts[-1].end

    def text(self, src):
        return re.sub(r'\s*&\s*\n\s*&?\s*', '', src.text[self.pos:self.end])

    @property
    def mid_subs(self):
        return any(self.subs[:-1])


def find_refs(toks, stmt):
    """All derived-type designators among a statement's tokens (outermost first)."""
    out = []
    n = len(toks)
    i = 0
    while i < n:
        t = toks[i]
        if t.k != ID or (i > 0 and toks[i - 1].s == '%'):
            i += 1
            continue
        j = i + 1
        parts = [t]
        subs = []
        inner = []
        while True:
            has = False
            if j < n and toks[j].s == '(' and toks[j].k == OP:
                q = match_paren(toks, j)
                if q < 0:
                    break
                has = True
                inner.append((j + 1, q))
                j2 = q + 1
            else:
                j2 = j
            if j2 + 1 < n and toks[j2].s == '%' and toks[j2 + 1].k == ID:
                subs.append(has)
                parts.append(toks[j2 + 1])
                j = j2 + 2
            else:
                # the chain ends at the last name; has describes that name's own subscripts
                subs.append(has)
                break
        if len(parts) > 1:
            last = toks.index(parts[-1], i)
            out.append(Ref(toks[i:last + 1], parts, subs, stmt))
            for a, b in inner:
                if b <= last:       # subscripts before the last name: the main scan skips them
                    out.extend(find_refs(toks[a:b], stmt))
            i = last + 1
        else:
            i += 1
    return out


class Region(object):
    """One outermost offloaded construct."""
    __slots__ = ('kind', 'first', 'last', 'proc', 'refs', 'loops', 'skip', 'cpp_head', 'unit')

    def __init__(self, kind, first, proc):
        self.kind = kind            # 'dc' or 'omp'
        self.first = first          # index of the first statement
        self.last = first           # index of the last statement
        self.proc = proc
        self.refs = []
        self.loops = []             # (kind, first, last) of every offloaded loop inside, itself included
        self.skip = None            # a reason, when the whole region is left alone
        self.cpp_head = None        # offset of the #if line, when alternative directives open it
        self.unit = None


def omp_class(st):
    """Classify a directive: 'offload-loop', 'offload-block', 'end-offload', 'loop' (a directive
    that must be followed by a do loop), 'standalone' or 'block'."""
    words = [x for x in st.info['words'] if x != '&']
    if not words:
        return 'standalone'
    text = ' '.join(words)
    if words[0] == 'end':
        if len(words) > 1 and words[1] == 'target' and not (len(words) > 2 and words[2] == 'data'):
            return 'end-offload'
        return 'standalone'
    # clause names can repeat directive words (private, map, ...): look at the leading words only
    lead = []
    for x in words:
        if x in ('target', 'teams', 'parallel', 'distribute', 'do', 'loop', 'simd', 'for', 'data',
                 'enter', 'exit', 'update', 'taskloop', 'masked', 'master', 'single', 'sections',
                 'workshare', 'task', 'critical', 'atomic', 'ordered', 'scope', 'declare', 'section',
                 'barrier', 'taskwait', 'flush', 'threadprivate', 'cancel'):
            lead.append(x)
        else:
            break
    ltext = ' '.join(lead)
    if lead and lead[0] == 'target':
        if len(lead) > 1 and lead[1] in ('data', 'enter', 'exit', 'update'):
            return 'block' if lead[1] == 'data' else 'standalone'
        if any(x in OMP_LOOP_WORDS for x in lead[1:]):
            return 'offload-loop'
        return 'offload-block'
    for s in OMP_STANDALONE:
        if ltext.startswith(s):
            return 'standalone'
    if lead and lead[0] == 'atomic':
        return 'standalone'
    if any(x in OMP_LOOP_WORDS for x in lead):
        return 'loop'
    return 'block'


INQUIRIES = ('allocated', 'associated', 'present')


def find_regions(unit):
    """The outermost offloaded constructs of a file, each with its references."""
    stmts = unit.src.stmts
    regions = []
    n = len(stmts)
    i = 0
    while i < n:
        st = stmts[i]
        start_kind = None
        if st.kind == 'dc':
            start_kind = 'dc'
        elif st.kind == 'omp':
            c = omp_class(st)
            if c in ('offload-loop', 'offload-block'):
                start_kind = c
        if start_kind is None:
            i += 1
            continue
        proc = unit.proc_at(i)
        reg = Region('dc' if start_kind == 'dc' else 'omp', i, proc)
        reg.unit = unit
        last = _region_end(stmts, i, start_kind)
        if last < 0:
            reg.skip = 'could not find the end of the construct'
            reg.last = i
            regions.append(reg)
            i += 1
            continue
        reg.last = last
        _scan_region(unit, reg)
        regions.append(reg)
        i = last + 1
    _merge_cpp_alternatives(unit, regions)
    return regions


def _region_end(stmts, i, start_kind):
    """Index of the last statement of the offloaded construct starting at statement i."""
    n = len(stmts)
    if start_kind == 'offload-block':
        depth = 0
        for j in range(i + 1, n):
            s = stmts[j]
            if s.kind == 'omp':
                c = omp_class(s)
                if c == 'offload-block':
                    depth += 1
                elif c == 'end-offload':
                    w = [x for x in s.info['words'] if x != '&']
                    if any(x in OMP_LOOP_WORDS for x in w[2:]):
                        continue        # the end directive of a loop construct inside the block
                    if depth == 0:
                        return j
                    depth -= 1
            elif s.kind in ('endproc', 'proc', 'contains', 'endunit'):
                return -1
        return -1
    j = i
    if start_kind == 'offload-loop':
        j = i + 1
        while j < n and stmts[j].kind == 'omp':
            j += 1          # further directives stacked on the same loop
        if j >= n or stmts[j].kind not in ('do', 'dc'):
            return -1
    # stmts[j] opens a do construct: find its enddo
    depth = 0
    for q in range(j, n):
        k = stmts[q].kind
        if k in ('do', 'dc'):
            if stmts[q].info.get('old_label'):
                return -1
            depth += 1
        elif k == 'enddo':
            depth -= 1
            if depth == 0:
                if start_kind == 'offload-loop' and q + 1 < n and stmts[q + 1].kind == 'omp' \
                        and omp_class(stmts[q + 1]) == 'end-offload':
                    return q + 1
                return q
        elif k in ('endproc', 'proc', 'contains', 'endunit'):
            return -1
    return -1


def _merge_cpp_alternatives(unit, regions):
    """Alternative offload directives in the branches of one #if, before one loop, were found as
    one region that starts inside the #if.  If the directives are all that the #if holds, the
    region is taken to start at the #if line; otherwise it is left alone."""
    src = unit.src
    stmts = src.stmts
    for reg in regions:
        if reg.skip:
            continue
        first, last = stmts[reg.first], stmts[reg.last]
        if first.cpp_id == last.cpp_id:
            continue
        ok = reg.kind == 'omp' and first.cpp_id in src.cpp_open
        if ok:
            head, parent = src.cpp_open[first.cpp_id]
            ok = parent == last.cpp_id
            q = reg.first
            while ok and q <= reg.last and stmts[q].kind == 'omp':
                c = stmts[q].cpp_id
                ok = c == parent or src.cpp_open.get(c) == (head, parent)
                q += 1
            ok = ok and all(stmts[x].cpp_id == parent or stmts[x].cpp_id in src.cpp_open
                            and src.cpp_open[stmts[x].cpp_id][0] > head for x in range(q, reg.last + 1))
        if ok:
            reg.cpp_head = head
        else:
            reg.skip = 'the construct crosses a preprocessor conditional'


def _has_inquiry(toks):
    return any(t.k == ID and t.l in INQUIRIES for t in toks)


def _jump_kind(toks):
    """'loop' for an unnamed cycle or exit, 'far' for a statement that may leave more than the
    innermost loop, None for anything else."""
    if toks and toks[0].k == NUM:
        toks = toks[1:]
    if not toks or toks[0].k != ID:
        return None
    w = toks[0].l
    nxt = toks[1] if len(toks) > 1 else None
    if w in ('cycle', 'exit'):
        if nxt is None:
            return 'loop'
        return 'far' if (nxt.k == ID and len(toks) == 2) else None
    if w in ('return', 'stop'):
        return 'far' if (nxt is None or nxt.s not in ('=', '(', '%', '=>')) else None
    if w == 'goto' or (w == 'go' and nxt is not None and nxt.l == 'to'):
        return 'far'
    if w == 'error' and nxt is not None and nxt.l == 'stop':
        return 'far'
    return None


def _whole_argument(toks, r):
    """If reference r is by itself an actual argument: (the name token of the procedure called,
    the position of the argument, its keyword or None).  Otherwise None."""
    p = -1
    for q, t in enumerate(toks):
        if t is r.toks[0]:
            p = q
            break
    e = p + len(r.toks)
    if p < 1 or e >= len(toks) or toks[e].s not in (',', ')'):
        return None
    b = p - 1
    keyword = None
    if toks[b].s == '=' and b >= 2 and toks[b - 1].k == ID and toks[b - 2].s in ('(', ','):
        keyword = toks[b - 1].l
        b -= 2
    if toks[b].s not in ('(', ','):
        return None
    depth = 0
    index = 0
    for q in range(b, -1, -1):
        x = toks[q].s
        if toks[q].k != OP:
            continue
        if x == ')':
            depth += 1
        elif x == ',' and depth == 0:
            index += 1
        elif x == '(':
            if depth == 0:
                if q > 0 and toks[q - 1].k == ID and not (q > 1 and toks[q - 2].s == '%'):
                    return toks[q - 1], index, keyword
                return None
            depth -= 1
    return None


def _scan_region(unit, reg):
    """Collect the references of a region.  Each is marked with what it proves about the presence
    of the members it names (Ref.ev): nothing, if the reference is under a condition of any kind."""
    stmts = unit.src.stmts
    first_loop = reg.first
    if reg.kind == 'omp':
        j = reg.first + 1
        while j <= reg.last and stmts[j].kind == 'omp':
            j += 1
        first_loop = j if (j <= reg.last and stmts[j].kind in ('do', 'dc')) else -1
    cpp0 = stmts[reg.last].cpp_id
    cond = []           # one entry per open construct: True if its body runs conditionally
    state = {'loops': 0, 'jump': None}
    # 'jump': the loop depth at which a cycle or exit was met; what follows it in that loop may be
    # skipped.  0 for a statement that may leave further (return, a named cycle), until the end.

    def take(toks, st, context, ev):
        rs = find_refs(toks, st)
        for r in rs:
            r.context = context
            r.ev = ev
            r.cpp = st.cpp_id != cpp0
            r.region = reg
            reg.refs.append(r)
        return rs

    def jumped(toks):
        jk = _jump_kind(toks)
        if jk is None:
            return
        d = state['loops'] if jk == 'loop' else 0
        state['jump'] = d if state['jump'] is None else min(d, state['jump'])

    for q in range(reg.first, reg.last + 1):
        st = stmts[q]
        k = st.kind
        toks = st.toks
        ev = None if (state['jump'] is not None or any(cond) or _has_inquiry(toks)) else 'body'
        if k == 'dc':
            hdr = _dc_parts(st)
            reg.loops.append(('dc', q))
            outer = q == reg.first and reg.kind == 'dc'
            take(hdr['bounds'], st, 'bounds' if outer else 'body', 'sure' if q == first_loop else ev)
            take(hdr['mask'], st, 'mask', ev)
            take(hdr['locality'], st, 'locality', None)
            cond.append(bool(hdr['mask']))
            state['loops'] += 1
        elif k == 'do':
            take(toks, st, 'body', 'sure' if q == first_loop else ev)
            cond.append(False)
            state['loops'] += 1
        elif k == 'enddo':
            if cond:
                cond.pop()
            state['loops'] -= 1
            if state['jump'] and state['loops'] < state['jump']:
                state['jump'] = None
        elif k == 'omp':
            if q == reg.first or omp_class(st) in ('offload-loop', 'offload-block'):
                reg.loops.append(('omp', q))
            take(toks, st, 'directive', None)
        elif k == 'ifthen':
            a, b = st.info['cond']
            take(toks[a:b], st, 'body', ev)
            cond.append(True)
        elif k == 'elseif':
            a, b = st.info['cond']
            take(toks[a:b], st, 'body', None)
        elif k == 'else':
            pass
        elif k in ('endif', 'endselect', 'endwhere', 'endforall'):
            if cond:
                cond.pop()
        elif k in ('select', 'where', 'forall'):
            take(toks, st, 'body', ev)
            cond.append(True)
        elif k in ('ifstmt', 'wherestmt'):
            act = st.info['action']
            take(toks[:act], st, 'body', ev)
            rs = take(toks[act:], st, 'body', None)
            eq = top_index(toks, ('=', '=>'), act)
            for r in rs:
                if eq > act and r.toks[0] is toks[act] and _lhs_is(toks, act, eq, r):
                    r.defined = True
                r.callee = _whole_argument(toks, r)
                r.actual = r.callee is not None and toks[act].l == 'call' and r.callee[0] is toks[act + 1]
            jumped(toks[act:])
        else:
            rs = take(toks, st, 'body', ev)
            if k == 'assign':
                i0, eq = st.info['i0'], st.info['eq']
                for r in rs:
                    if r.toks[0] is toks[i0] and _lhs_is(toks, i0, eq, r):
                        r.defined = True
            for r in rs:
                r.callee = _whole_argument(toks, r)
                r.actual = r.callee is not None and k == 'call' and len(toks) > 1 and r.callee[0] is toks[1]
            jumped(toks)
    # a second pass for inquiry functions, over every statement
    by_stmt = {}
    for r in reg.refs:
        by_stmt.setdefault(r.stmt.idx, []).append(r)
    for idx, rs in by_stmt.items():
        _mark_inquiries(stmts[idx].toks, rs)


def _lhs_is(toks, i0, eq, r):
    """True if ref r is the whole left-hand side toks[i0:eq] (apart from its last subscripts)."""
    last = r.parts[-1]
    p = i0
    while p < eq and toks[p] is not last:
        p += 1
    if p >= eq:
        return False
    rest = toks[p + 1:eq]
    if not rest:
        return True
    return rest[0].s == '(' and match_paren(toks, p + 1) == eq - 1


def _mark_inquiries(toks, refs):
    """Mark references that are the argument of allocated(), associated() or present(): with the
    offsets of the whole call when the reference is its only argument, else with True."""
    for r in refs:
        p = -1
        for q, t in enumerate(toks):
            if t is r.toks[0]:
                p = q
                break
        if p >= 2 and toks[p - 1].s == '(' and toks[p - 2].l in INQUIRIES:
            e = p + len(r.toks)
            if e < len(toks) and toks[e].s == ')':
                r.inquiry = (toks[p - 2].pos, toks[e].end)
            else:
                r.inquiry = True


def _dc_parts(st):
    """Split a do concurrent statement into the tokens of its index limits, mask and locality."""
    toks = st.toks
    i0 = st.info.get('i0', 0)
    p = i0 + 2
    out = {'bounds': [], 'mask': [], 'locality': [], 'names': []}
    if p >= len(toks) or toks[p].s != '(':
        return out
    q = match_paren(toks, p)
    inner = toks[p + 1:q]
    dc = top_index(inner, ('::',))
    if dc >= 0:
        inner = inner[dc + 1:]
    for part in split_top(inner):
        if len(part) >= 2 and part[0].k == ID and part[1].s == '=':
            out['names'].append(part[0].l)
            out['bounds'].extend(part[2:])
        elif len(part) == 2 and part[0].k == ID and part[1].k == ID:
            out['names'].append(part[0].l)      # "j=SZJ_(G)" written through a macro
        else:
            out['mask'].extend(part)
    out['locality'] = toks[q + 1:]
    return out


# ----------------------------------------------------------------------------------------------
# Deciding what to do with each reference
# ----------------------------------------------------------------------------------------------

OK = 'ok'
# reasons a reference is left as written
R_BOUNDS = 'do concurrent limit'
R_MID = 'subscript before the last component'
R_UNRES = 'base not declared here'
R_NOTYPE = 'type defined outside the tree'
R_DIFFERS = 'alternative definitions of the type differ'
R_BOUND = 'type-bound procedure'
R_DTVAL = 'derived-type value'
R_CHAR = 'character component'
R_PTR = 'pointer component'
R_DEFSCALAR = 'scalar component assigned in the loop'
R_INQ = 'argument of an inquiry function'
R_GUARD = 'may be absent'
R_LOCALITY = 'in a locality specifier'
R_ASSOC = 'base is an associate name'
R_REGION = 'construct left alone'
R_PROC = 'procedure pointer component'
R_CPP = 'inside a preprocessor conditional'
R_ACTUAL = 'passed to an allocatable or pointer dummy argument'
R_STATIC = 'may be absent, and cannot be tested in a static-memory build'
R_DEVSCALAR = 'scalar component assigned in another offloaded loop'
W_WHOLE = 'structure used whole'       # not a reference: reported beside them


def owner_type(r):
    """The name of the type that holds the last component of a resolved reference."""
    return r.decls[-2].tname if len(r.decls) > 1 else r.base_decl.tname


def writes_scalar(r, tindex):
    """True if a resolved reference is a scalar component that its statement may assign."""
    if not r.decls or r.decls[-1].rank or r.decls[-1].spec in ('type', 'class'):
        return False
    return bool(r.defined or (r.actual and tindex.may_define(r.callee[0].l, r.callee[1], r.callee[2])))


def classify_ref(r, unit, tindex, opts):
    """Resolve a reference and set r.status to OK or to the reason it is left as written."""
    proc = r.region.proc
    path = r.path
    base = path[0]
    if proc is not None and base in proc.assoc_names:
        r.status = R_ASSOC
        return
    d = unit.lookup(proc, base) if proc is not None else unit.module_decls.get(base)
    if d is None or d.spec not in ('type', 'class') or not d.tname:
        r.status = R_UNRES
        return
    r.base_decl = d
    decls = []
    tname = d.tname
    for nm in path[1:]:
        c, why = tindex.component(tname, nm, unit.src.path)
        if c is None or why != 'ok':
            r.status = {'notype': R_NOTYPE, 'nocomp': R_NOTYPE, 'bound': R_BOUND,
                        'differs': R_DIFFERS}[why]
            r.decls = None
            return
        decls.append(c)
        tname = c.tname
    r.decls = decls
    last = decls[-1]
    if r.context == 'locality':
        r.status = R_LOCALITY
    elif r.cpp:
        r.status = R_CPP
    elif r.mid_subs:
        r.status = R_MID
    elif any(c.rank > 0 for c in decls[:-1]) or d.rank > 0:
        r.status = R_MID
    elif last.proc:
        r.status = R_PROC
    elif last.spec in ('type', 'class'):
        r.status = R_DTVAL
    elif last.spec == 'character':
        r.status = R_CHAR
    elif last.pointer and last.rank > 0 and (opts.pointer_members == 'leave' or last.macro):
        r.status = R_PTR
    elif r.inquiry and (r.inquiry is True or not (last.pointer and last.rank > 0)):
        # associated(X%p) may name the local pointer instead: it has the status of X%p
        r.status = R_INQ
    elif r.context == 'bounds' and not opts.dc_bounds:
        r.status = R_BOUNDS
    elif last.rank == 0 and (r.defined or (r.actual and tindex.may_define(r.callee[0].l, r.callee[1],
                                                                         r.callee[2]))):
        r.status = R_DEFSCALAR
    elif r.callee is not None and tindex.is_picky(r.callee[0].l):
        r.status = R_ACTUAL
    elif last.rank == 0 and (owner_type(r), last.name) in tindex.device_written:
        r.status = R_DEVSCALAR
    else:
        r.status = OK


def soft_links(r, known=None):
    """The prefixes of a reference's path that may be absent at run time, as (path, test):
    test is the inquiry that tells whether the prefix exists.  known(type, component), when
    given, says which components are present whenever their structure is, and those are skipped
    unless they are themselves structures (a wrong guess about an array is an association with
    an unallocated array; a wrong guess about a structure on the way would be a bad address)."""
    out = []
    d = r.base_decl
    if d.optional:
        out.append((r.path[:1], 'present'))
    if d.pointer:
        out.append((r.path[:1], 'associated'))
    elif d.allocatable:
        out.append((r.path[:1], 'allocated'))
    tname = d.tname
    for i, c in enumerate(r.decls):
        leaf = c.spec not in ('type', 'class')
        if (c.pointer or c.allocatable) and not (leaf and known is not None and known(tname, c.name)):
            out.append((r.path[:i + 2], 'associated' if c.pointer else 'allocated'))
        tname = c.tname
    return out


def link_decl(r, pth):
    """The declaration of the entity that a prefix of a reference's path names."""
    return r.base_decl if len(pth) == 1 else r.decls[len(pth) - 2]


ALLOC_WORDS = ('allocate', 'alloc_')
ALLOC_CALLS = ('safe_alloc_ptr', 'safe_alloc_alloc')
END_PROC_RE = re.compile(r'end|destroy|dealloc|free|clean|finish|final|close')


def _alloc_objects(st, words, first_only=()):
    """The designators that a statement allocates (or deallocates): the leading designator of each
    item in the parenthesised list after one of the given words."""
    toks = st.toks
    out = []
    for p, t in enumerate(toks):
        if t.k != ID or (t.l not in words and t.l not in first_only) or p + 1 >= len(toks) \
                or toks[p + 1].s != '(' or (p > 0 and toks[p - 1].s == '%'):
            continue
        e = match_paren(toks, p + 1)
        if e < 0:
            continue
        items = split_top(toks[p + 2:e])
        if t.l in first_only:
            items = items[:1]
        for it in items:
            dc = top_index(it, ('::',))
            if dc >= 0:
                it = it[dc + 1:]
            if not it or top_index(it, ('=',)) >= 0:
                continue            # stat=, source=, mold=, errmsg=
            for r in find_refs(it, st):
                if r.toks[0] is it[0]:
                    out.append(r)
                break
    return out


def allocation_sites(units, tindex):
    """Which components are taken as always present.  Returns the set of (type, component) whose
    every allocation in the tree is unconditional: outside any if, select, where or loop of its
    procedure and not after a return, in a procedure that has an unconditional call somewhere in
    the tree (or is never called by name in it); and which is not deallocated, nullified or
    pointed elsewhere outside a clean-up procedure.  This rests on one assumption: the procedure
    that sets a structure up has run before a loop that uses the structure is reached."""
    bad = {}            # (type, component) -> True if some allocation of it is conditional
    sites = {}          # (type, component) -> procedures (unit index, name) that allocate it
    calls = {}          # procedure name -> [(conditional, calling procedure name or None)]

    def again(guard):
        """True for the test that guards a set-up procedure against being run twice."""
        return any(t.k == ID and (t.l == 'associated' or 'initialized' in t.l) for t in guard)

    for u in units:
        open_ = []          # one entry per open construct: the tokens of an if condition, or ()
        returned = False
        proc = None
        for st in u.src.stmts:
            k = st.kind
            if k in ('proc', 'mproc'):
                open_ = []
                returned = False
                proc = u.proc_at(st.idx)
                continue
            if st.omp:
                continue
            toks = st.toks
            if k == 'ifthen':
                open_.append(toks[st.info['cond'][0]:st.info['cond'][1]])
            elif k in ('select', 'do', 'dc', 'where', 'forall'):
                open_.append(())
            elif k in ('endif', 'endselect', 'enddo', 'endwhere', 'endforall'):
                if open_:
                    open_.pop()
            act = st.info.get('action', 0) if k in ('ifstmt', 'wherestmt') else 0
            w0 = toks[act].l if act < len(toks) else ''
            if (w0 == 'return' and act + 1 == len(toks)) or w0 == 'goto':
                # leaving early makes what follows conditional, unless this is the return of a
                # set-up procedure that finds its structure already set up
                guard = toks[st.info['cond'][0]:st.info['cond'][1]] if act else (open_[-1] if open_ else ())
                if not again(guard):
                    returned = True
            here = bool(open_) or returned or k in ('ifstmt', 'wherestmt')
            if act < len(toks) and toks[act].l == 'call' and act + 1 < len(toks) \
                    and toks[act + 1].k == ID and not (act + 2 < len(toks) and toks[act + 2].s == '%'):
                calls.setdefault(toks[act + 1].l, []).append((here, proc.name if proc else None))
            if proc is None:
                continue
            marks = []          # (reference, is this use a conditional allocation or a removal)
            for r in _alloc_objects(st, ALLOC_WORDS, ALLOC_CALLS):
                marks.append((r, here, True))
            for r in _alloc_objects(st, ('deallocate', 'dealloc_', 'nullify')):
                marks.append((r, END_PROC_RE.search(proc.name) is None, False))
            eq = top_index(toks, ('=>',), act)
            if eq > act:
                for r in find_refs(toks[act:eq], st):
                    if r.toks[0] is toks[act]:
                        marks.append((r, True, False))
                    break
            if any(t.k == ID and t.l == 'move_alloc' for t in toks):
                for r in find_refs(toks, st):
                    marks.append((r, True, False))
            for r, is_bad, is_site in marks:
                d = u.lookup(proc, r.path[0])
                if d is None or not d.tname:
                    continue
                tname = d.tname
                for nm in r.path[1:-1]:
                    c, why = tindex.component(tname, nm, u.src.path)
                    tname = c.tname if c is not None else None
                    if tname is None:
                        break
                if tname is None:
                    continue
                key = (tname, r.path[-1])
                bad[key] = bad.get(key, False) or is_bad
                if is_site:
                    sites.setdefault(key, set()).add(proc.name)
    # procedures whose every call in the tree is under a condition
    cond_proc = set()
    names = dict(calls)
    for g, specs in tindex.generics.items():
        if g in calls:
            for sp in specs:
                names.setdefault(sp, [])
                names[sp] = names[sp] + calls[g]
    for name, cs in names.items():
        if cs and all(c for c, caller in cs):
            cond_proc.add(name)
    return set(k for k, v in bad.items() if not v and k in sites
               and not any(pn in cond_proc for pn in sites[k]))


MARK = '! [rewrite_offload_refs]'
STYLE_LINE = 120        # the marker goes on a line of its own rather than pass MOM6's line limit
R_NAME = 'alias name already in use'
R_KIND = 'pointer component whose kind cannot be redeclared'

NOTES = {
    R_MID: 'a structure is selected by a subscript inside the loop: hold the member in its own array '
           '(structure of arrays), or select the structure once outside the loop',
    R_INQ: 'test the allocation status before the loop and keep the answer in a logical variable',
    R_GUARD: 'the member may be absent and the loop uses it only under a condition: --guard=test '
             'makes a second copy of the loop for the case that it is present',
    R_CPP: 'the reference is inside a preprocessor conditional that the loop contains',
    W_WHOLE: 'the construct uses the structure itself, usually as an argument of a procedure it calls, '
             'so the structure is still mapped for it: pass the members the procedure needs instead',
    R_DEVSCALAR: 'an offloaded loop somewhere in the tree assigns this scalar component, so the device '
                 'may hold a newer value than the host; an associate name would pass the host value',
    R_STATIC: 'the member is declared with ALLOCABLE_ or PTR_, so a test of it compiles only in a '
              'dynamic-memory build, and this file does not include MOM_memory.h, which says which '
              'kind of build it is',
    R_ACTUAL: 'the member is passed whole to a procedure whose dummy argument is allocatable or a pointer',
    R_PTR: 'pointer array component, left as written by --pointer-members=leave',
    R_DTVAL: 'a whole derived-type value is used in the loop: pass or name its components instead',
    R_CHAR: 'character component in an offloaded loop',
    R_DEFSCALAR: 'a scalar component is assigned inside the loop: assign a local variable and copy '
                 'it back after the loop',
    R_UNRES: 'the base variable is not declared in this file (use-associated or an associate name)',
    R_NOTYPE: 'the type is defined outside the source tree, so its components are unknown',
    R_DIFFERS: 'the alternative definitions of the type under config_src disagree about this component',
    R_BOUND: 'type-bound procedure reference',
    R_PROC: 'procedure pointer component',
    R_LOCALITY: 'a component cannot appear in a locality specifier',
    R_ASSOC: 'the base is itself an associate name',
    R_NAME: 'the name the alias would have is already used in this procedure',
    R_KIND: 'the component has a kind selector that may not be visible where the alias is declared',
    R_BOUNDS: 'limits of a do concurrent header are evaluated on the host and cost nothing',
}
# reasons that are deliberate, not shortcomings: --strict does not count them
BENIGN = (R_BOUNDS, R_PTR)


class Alias(object):
    __slots__ = ('name', 'selector', 'path', 'pointer', 'decl', 'tested')

    def __init__(self, name, selector, path, pointer, decl):
        self.name = name
        self.selector = selector    # the designator as written, e.g. G%mask2dT
        self.path = path
        self.pointer = pointer      # a local pointer alias rather than an associate name
        self.decl = decl
        self.tested = False         # used only in the copy of the loop where its members exist


class Plan(object):
    """What to do with one region."""
    __slots__ = ('region', 'aliases', 'repl', 'tests', 'two', 'left', 'action', 'inq_true', 'checks')

    def __init__(self, region):
        self.region = region
        self.aliases = []       # Alias objects, in order of first use
        self.repl = []          # (ref, alias) to replace
        self.tests = []         # (selector text, inquiry name, only in a dynamic-memory build)
        self.two = False        # two copies of the loop under a run-time test
        self.left = []          # (ref, reason) left as written
        self.action = 'none'
        self.inq_true = []      # (start, end) of inquiry calls that are true in the tested copy
        self.checks = []        # (selector, inquiry, dynamic-memory only) assumed present untested


def selector_text(r, n):
    """The source text of the first n names of a reference, e.g. G%mask2dT."""
    return '%'.join(t.s for t in r.parts[:n])


def _kind_ok(d):
    return d.spec in ('real', 'integer', 'logical', 'complex') and \
        (d.kindsel == '' or re.match(r'^(kind=)?\d+$', d.kindsel) is not None)


def alias_name(parts):
    """The name an alias takes: the designator with _ for %, cut to the 63 characters a name may have."""
    name = '_'.join(t.s for t in parts)
    if len(name) > 63:
        name = '%s_%08x' % (name[:54], zlib.crc32(name.lower().encode('ascii', 'replace')) & 0xffffffff)
    return name


def plan_region(reg, unit, tindex, opts, proc_state):
    """Decide what happens to every reference of a region.  proc_state carries what is shared by
    the regions of one procedure: alias names in use, pointer aliases to declare, the flag."""
    src = unit.src
    stmts = src.stmts
    plan = Plan(reg)
    s_pos = region_span(src, reg)[0]
    ls = src.line_start(s_pos)
    if ls > 0 and MARK in src.text[src.line_start(ls - 1):ls]:
        plan.action = 'already rewritten'
        return plan
    for r in reg.refs:
        classify_ref(r, unit, tindex, opts)
    if not reg.refs:
        plan.action = 'left: ' + reg.skip if reg.skip else 'no references'
        return plan
    why = reg.skip
    if why is None and reg.proc is None:
        why = 'not inside a procedure'
    elif why is None and any(stmts[q].cpp_id in unit.unbalanced_cpp for q in range(reg.first, reg.last + 1)):
        why = 'a preprocessor branch opens or closes a loop'
    elif why is None and reg.kind == 'dc' and reg.first > 0 and stmts[reg.first - 1].kind == 'omp' \
            and omp_class(stmts[reg.first - 1]) == 'loop':
        why = 'an OpenMP loop directive is attached to the loop'
    if why:
        plan.action = 'left: ' + why
        for r in reg.refs:
            plan.left.append((r, R_REGION))
        return plan

    # a scalar that the loop assigns is left as written everywhere in the loop: an associate name
    # of a scalar is copied to the device by value, so reads through it could miss the assignment
    assigned = set(r.path for r in reg.refs if r.status == R_DEFSCALAR)
    for r in reg.refs:
        if r.status in (OK, R_DEVSCALAR) and r.path in assigned:
            r.status = R_DEFSCALAR

    # What the loop itself proves to be present.  A member counts only if the loop uses it
    # unconditionally; with --guard=strict, only if the loop's own limits name it.
    known = opts.known
    accept = ('sure',) if opts.guard == 'strict' else ('sure', 'body')
    evident = set()
    for r in reg.refs:
        if r.decls is None or r.inquiry or r.mid_subs or r.ev not in accept:
            continue
        for pth, test in soft_links(r, known):
            evident.add((pth, test))

    taken = proc_state['taken']
    names = proc_state['names']         # alias name (lower case) -> path
    by_path = {}
    tests = {}
    for r in reg.refs:
        if r.status != OK:
            continue
        d = r.decls[-1]
        is_ptr = d.pointer and d.rank > 0
        if is_ptr and (not _kind_ok(d) or not proc_state['can_declare'] or reg.proc.pure):
            # a local pointer cannot be declared for it, or may not be pointed at it here
            r.status = R_PTR if _kind_ok(d) else R_KIND
            continue
        if is_ptr and r.inquiry is True:
            r.status = R_INQ
            continue
        name = alias_name(r.parts)
        low = name.lower()
        if (low in taken and names.get(low) != r.path) or names.get(low, r.path) != r.path:
            # the plain name is in use: try it with a suffix (the line grows by three characters)
            name = alias_name(r.parts)[:60] + '_dt'
            low = name.lower()
            if (low in taken and names.get(low) != r.path) or names.get(low, r.path) != r.path:
                r.status = R_NAME
                continue
        missing = [(pth, test) for pth, test in soft_links(r, known) if (pth, test) not in evident
                   and not (is_ptr and pth == r.path)]
        if missing and opts.guard == 'assume':
            # take the member itself on trust, but never a base variable or a parent structure
            missing = [(pth, test) for pth, test in missing if pth != r.path]
        if missing and (opts.guard == 'leave' or not proc_state['can_declare']):
            r.status = R_GUARD
            continue
        if any(link_decl(r, pth).macro for pth, test in missing) and not unit.memory_macros:
            r.status = R_STATIC
            continue
        a = by_path.get(r.path)
        if a is None:
            a = Alias(name, selector_text(r, len(r.parts)), r.path, is_ptr, d)
            by_path[r.path] = a
            plan.aliases.append(a)
            names[low] = r.path
        if missing:
            a.tested = True
        for pth, test in missing:
            tests[(pth, test)] = (selector_text(r, len(pth)), link_decl(r, pth).macro)
        plan.repl.append((r, a))
    if tests:
        # no second copy of a construct that carries a construct name or a statement label
        labelled = any(stmts[q].info.get('label') or stmts[q].toks[0].k == NUM
                       for q in range(reg.first, reg.last + 1) if not stmts[q].omp)
        if labelled:
            keep = []
            for r, a in plan.repl:
                if a.tested:
                    r.status = R_GUARD
                else:
                    keep.append((r, a))
            plan.repl = keep
            plan.aliases = [a for a in plan.aliases if not a.tested]
            tests = {}
    if tests:
        plan.two = True
        order = sorted(tests, key=lambda k: (len(k[0]), k[0], k[1] != 'present'))
        plan.tests = [(tests[k][0], k[1], tests[k][1]) for k in order]
        tested = set(k[0] for k in order)
        # inquiries about a tested member are true in the copy that runs when the tests pass
        for r in reg.refs:
            if r.status == R_INQ and r.path in tested and r.inquiry not in (True, False):
                plan.inq_true.append(r)
                r.status = OK
    for r in reg.refs:
        if r.status != OK:
            plan.left.append((r, r.status))
    if plan.repl:
        plan.action = 'two versions' if plan.two else 'rewritten'
        # what the untested aliases take on trust (--check-present turns these into run-time checks)
        for r, a in plan.repl:
            if a.tested:
                continue
            for pth, test in soft_links(r):
                macro = link_decl(r, pth).macro
                if not (a.pointer and pth == r.path) and not (macro and not unit.memory_macros):
                    c = (selector_text(r, len(pth)), test, macro)
                    if c not in plan.checks:
                        plan.checks.append(c)
    else:
        plan.action = 'nothing to rewrite'
    return plan


# ----------------------------------------------------------------------------------------------
# Producing the new text
# ----------------------------------------------------------------------------------------------

def wrap_list(head, items, indent, width):
    """Lines for "<head>(item, item, ...)", continued with '&' to fit the width.  An item too
    long for a line of its own is broken after its '=>'."""
    lines = []
    cur = indent + head + '('
    pad = indent + ' ' * (len(head) + 1)
    for i, it in enumerate(items):
        piece = it + (', ' if i < len(items) - 1 else ')')
        if len(cur) + len(piece.rstrip()) > width - 2 and cur.strip() != head + '(':
            lines.append(cur.rstrip() + ' &')
            cur = pad
        if len(cur) + len(piece.rstrip()) > width - 2 and ' => ' in piece:
            name, sel = piece.split(' => ', 1)
            lines.append(cur + name + ' => &')
            cur = pad + '    '
            piece = sel
        cur += piece
    lines.append(cur)
    return lines


def apply_edits(text, base, edits):
    """Apply (start, end, replacement) edits, given as file offsets, to text that starts at base."""
    out = []
    pos = 0
    for a, b, new in sorted(edits):
        a -= base
        b -= base
        if a < pos:
            raise ValueError('overlapping edits')
        out.append(text[pos:a])
        out.append(new)
        pos = b
    out.append(text[pos:])
    return ''.join(out)


def region_span(src, reg):
    """(start, end) offsets of a region's text."""
    stmts = src.stmts
    first, last = stmts[reg.first], stmts[reg.last]
    if reg.cpp_head is not None:
        return reg.cpp_head, last.end
    return src.omp_starts.get(first.pos, first.pos), last.end


def render_region(plan, unit, opts, proc_state, floor):
    """The edit (start, end, text) that rewrites a region, and None; or None and the reason the
    construct cannot be rewritten where it stands.  floor is the end of the previous edit."""
    src = unit.src
    text = src.text
    reg = plan.region
    s_pos, e_pos = region_span(src, reg)
    ls = src.line_start(s_pos)
    le = src.line_end(e_pos)
    first = src.stmts[reg.first]
    fs = src.omp_starts.get(first.pos, first.pos)
    indent = re.match(r'[ \t]*', text[src.line_start(fs):fs]).group(0)
    pre = text[ls:s_pos]
    post = text[e_pos:le]
    if pre.strip() == '':
        cut0 = ls
        lead = ''
    else:
        k = pre.rstrip()
        if not k.endswith(';'):
            return None, 'text before the construct on its line was not understood'
        cut0 = ls + len(k[:-1].rstrip())
        lead = '\n'
    if post.strip() == '' or post.lstrip().startswith('!'):
        e_pos = le              # a comment after the construct stays on its line
        cut1 = le
        trail = ''
    else:
        m = re.match(r'\s*;[ \t]*', post)
        if not m:
            return None, 'text after the construct on its line was not understood'
        cut1 = e_pos + m.end()
        trail = '\n' + indent
        if text[cut1:le].strip() == '':
            trail = ''
            cut1 = le
    shared = False
    if cut0 < floor:
        # the construct before this one, on the same line, was rewritten and its edit ends where
        # this construct starts (on a new line of its own in the output)
        if floor != s_pos:
            return None, 'the construct shares a line with the one before it'
        cut0 = s_pos
        lead = ''
        shared = True

    body = text[s_pos:e_pos]
    start = '' if reg.cpp_head is not None else indent
    old_lines = (text[ls:s_pos] + body).split('\n')

    def version(tested):
        """The region text and its aliases for one copy: with the tested aliases or without."""
        edits = []
        used = []
        for r, a in plan.repl:
            if a.tested and not tested:
                continue
            edits.append((r.pos, r.end, a.name))
            if a not in used:
                used.append(a)
        if tested:
            for r in plan.inq_true:
                edits.append((r.inquiry[0], r.inquiry[1], '.true.'))
        new = start + apply_edits(body, s_pos, edits)
        for old, line in zip(old_lines, new.split('\n')):
            if len(line) > opts.max_line and len(line) > len(old):
                return None, used
        return new, used

    def head(used, mark=True):
        lines = []
        ptrs = [a for a in used if a.pointer]
        assoc = [a for a in used if not a.pointer]
        for a in ptrs:
            lines.append('%s%s => %s' % (indent, a.name, a.selector))
        if assoc:
            lines.extend(wrap_list('associate ', ['%s => %s' % (a.name, a.selector) for a in assoc],
                                   indent, opts.width))
        if lines and mark:
            if len(lines[-1]) + 2 + len(MARK) <= min(opts.max_line, STYLE_LINE):
                lines[-1] += '  ' + MARK
            else:
                lines.append(indent + MARK)
        return lines, bool(assoc)

    out = []
    copies = [version(True)] + ([version(False)] if plan.two else [])
    if any(c[0] is None for c in copies):
        return None, 'a rewritten line would be longer than %d characters' % opts.max_line
    if any(len(x) > opts.max_line for c in copies for x in head(c[1])[0]):
        return None, 'a generated line would be longer than %d characters' % opts.max_line
    def dynamic_only(lines, macro):
        # allocated() or associated() of an ALLOCABLE_ or PTR_ member compiles only in a
        # dynamic-memory build; in a static-memory build the member is always there
        return ['#ifndef STATIC_MEMORY_'] + lines + ['#endif'] if macro else lines

    if opts.check_present:
        where = '%s:%d' % (os.path.basename(src.path), src.line_of(s_pos))
        for sel, test, macro in plan.checks:
            lines = ['%sif (.not.%s(%s)) error stop "%s absent at %s"' % (indent, test, sel, sel, where)]
            if len(lines[0]) > opts.width:
                lines = ['%sif (.not.%s(%s)) &' % (indent, test, sel),
                         '%s  error stop "%s absent at %s"' % (indent, sel, where)]
            out.extend(dynamic_only(lines, macro))
    if plan.two:
        flag = proc_state['flag']
        proc_state['flag_used'] = True
        plain_first = not any(macro for sel, test, macro in plan.tests)
        if not plain_first:
            out.append('%s%s = .true.' % (indent, flag))
        for i, (sel, test, macro) in enumerate(plan.tests):
            if i == 0 and plain_first:
                lines = ['%s%s = %s(%s)' % (indent, flag, test, sel)]
                if len(lines[0]) > opts.width:
                    lines = ['%s%s = &' % (indent, flag), '%s  %s(%s)' % (indent, test, sel)]
            else:
                lines = ['%sif (%s) %s = %s(%s)' % (indent, flag, flag, test, sel)]
                if len(lines[0]) > opts.width:
                    lines = ['%sif (%s) &' % (indent, flag), '%s  %s = %s(%s)' % (indent, flag, test, sel)]
            out.extend(dynamic_only(lines, macro))
        out.append('%sif (%s) then' % (indent, flag))
    for n, (btext, used) in enumerate(copies):
        for a in used:
            if a.pointer:
                proc_state['pointers'][a.name.lower()] = a
        lines, has_assoc = head(used)
        if n == 1:
            out.append(indent + 'else' + ('' if lines else '  ' + MARK))
        out.extend(lines)
        out.append(btext)
        if has_assoc:
            out.append(indent + 'end associate')
    if plan.two:
        out.append(indent + 'endif')
    new = '\n'.join(out).replace('\n#endif\n#ifndef STATIC_MEMORY_\n', '\n')
    if shared and new.startswith('#'):
        new = '\n' + new        # a preprocessor line must start its own line
    elif shared and new.startswith(indent):
        new = new[len(indent):]
    return (cut0, cut1, lead + new + trail), None


def declaration_point(src, proc):
    """Where new declarations of a procedure go: (offset, True) to add lines after the line of its
    last declaration, (offset, False) to add them before that line, or None if neither works."""
    if proc is None or proc.last_decl is None:
        return None
    dst = src.stmts[proc.last_decl]
    ls = src.line_start(dst.pos)
    le = src.line_end(dst.end)
    after = src.text[dst.end:le]
    if after.strip() == '' or after.lstrip().startswith('!'):
        return le, True
    if src.text[ls:dst.pos].strip() == '':
        return ls, False
    return None


def rewrite_unit(unit, tindex, opts):
    """Rewrite one parsed file.  Returns (new text, list of Plan)."""
    src = unit.src
    stmts = src.stmts
    regions = unit.regions if unit.regions is not None else find_regions(unit)
    if opts.constructs != 'both':
        want = 'dc' if opts.constructs == 'do-concurrent' else 'omp'
        regions = [reg for reg in regions if reg.kind == want]
    plans = []
    edits = []
    states = {}
    floor = 0
    for reg in regions:
        proc = reg.proc
        key = id(proc)
        if key not in states:
            taken = unit.scope_names(proc)
            flag = 'members_present'
            while flag in taken:
                flag += '_'
            at = declaration_point(src, proc)
            states[key] = {'taken': taken, 'names': {}, 'pointers': {}, 'flag': flag, 'flag_used': False,
                           'can_declare': at is not None, 'at': at, 'proc': proc}
        st = states[key]
        plan = plan_region(reg, unit, tindex, opts, st)
        plans.append(plan)
        if plan.repl:
            e, why = render_region(plan, unit, opts, st, floor)
            if e is None:
                plan.action = 'left: ' + why
                for r, a in plan.repl:
                    plan.left.append((r, R_REGION))
                plan.repl = []
                plan.aliases = []
                plan.tests = []
                plan.inq_true = []
            else:
                edits.append(e)
                floor = e[1]
    # declarations of the pointer aliases and of the flag, beside each procedure's last declaration
    for st in states.values():
        lines = []
        for low in sorted(st['pointers']):
            a = st['pointers'][low]
            d = a.decl
            spec = d.spec + ('(%s)' % d.kindsel if d.kindsel else '')
            lines.append('%s, pointer :: %s(%s)  %s' % (spec, a.name, ','.join(':' * d.rank), MARK))
        if st['flag_used']:
            lines.append('logical :: %s  %s' % (st['flag'], MARK))
        if not lines:
            continue
        dst = stmts[st['proc'].last_decl]
        ind = re.match(r'[ \t]*', src.text[src.line_start(dst.pos):]).group(0)
        at, after = st['at']
        if after:
            edits.append((at, at, ''.join('\n' + ind + x for x in lines)))
        else:
            edits.append((at, at, ''.join(ind + x + '\n' for x in lines)))
    return apply_edits(src.text, 0, edits), plans


# ----------------------------------------------------------------------------------------------
# The tree, the report and the command line
# ----------------------------------------------------------------------------------------------

FORTRAN_EXT = ('.F90', '.f90')


def unbalanced_cpp_ids(src):
    """Ids of preprocessor branches that open or close a do construct without its partner."""
    net = {}
    for st in src.stmts:
        if st.cpp_id:
            if st.kind in ('do', 'dc'):
                net[st.cpp_id] = net.get(st.cpp_id, 0) + 1
            elif st.kind == 'enddo':
                net[st.cpp_id] = net.get(st.cpp_id, 0) - 1
    return set(k for k, v in net.items() if v != 0)


def load_unit(path):
    with open(path, 'rb') as f:
        raw = f.read()
    text = raw.decode('utf-8', 'surrogateescape')
    unit = Unit(Source(text, path))
    unit.unbalanced_cpp = unbalanced_cpp_ids(unit.src)
    return unit


def fortran_files(root, subdirs):
    out = []
    for sub in subdirs:
        top = os.path.join(root, sub)
        if os.path.isfile(top):
            out.append(top)
            continue
        for dp, dns, fns in os.walk(top, followlinks=True):
            dns.sort()
            for fn in sorted(fns):
                p = os.path.join(dp, fn)
                if fn.endswith(FORTRAN_EXT) and os.path.exists(p):
                    out.append(p)
    return out


def whole_uses(unit, reg):
    """The name tokens of derived type that a construct uses without naming a component, as in
    call f(CS, i).  Such a structure is still a variable of the construct, so it is still mapped,
    whatever is done about its members.  The limits of an outermost do concurrent loop are not
    counted: they are evaluated on the host."""
    out = []
    stmts = unit.src.stmts
    for q in range(reg.first, reg.last + 1):
        st = stmts[q]
        if st.kind == 'omp':
            continue
        toks = st.toks
        skip = set()
        if st.kind == 'dc' and q == reg.first and reg.kind == 'dc':
            skip = set(id(t) for t in _dc_parts(st)['bounds'])
        n = len(toks)
        for i, t in enumerate(toks):
            if t.k != ID or id(t) in skip or (i > 0 and toks[i - 1].s == '%'):
                continue
            j = i + 1
            if j < n and toks[j].s == '(' and toks[j].k == OP:
                j = match_paren(toks, j) + 1
                if j <= 0:
                    continue
            if j < n and toks[j].s == '%':
                continue        # the base of a component reference
            if i + 1 < n and toks[i + 1].s == '=' and i > 0 and toks[i - 1].s in ('(', ','):
                continue        # a keyword in an argument list
            if i > 1 and toks[i - 1].s == '(' and re.match(r'SZ[A-Z]*_$', toks[i - 2].s):
                continue        # SZI_(G) and its like: index limits, written as a macro
            d = unit.lookup(reg.proc, t.l)
            if d is None or d.spec not in ('type', 'class') or d.proc or d.parameter:
                continue
            out.append(t)
    return out


def plan_report(plan, unit):
    src = unit.src
    reg = plan.region
    s_pos, e_pos = region_span(src, reg)
    whole = [{'line': src.line_of(t.pos), 'text': t.s} for t in whole_uses(unit, reg)]
    left = {}
    for r, why in plan.left:
        left.setdefault(why, []).append({'line': src.line_of(r.pos), 'text': r.text(src)})
    return {'line': src.line_of(s_pos), 'end_line': src.line_of(e_pos), 'kind': reg.kind,
            'procedure': reg.proc.name if reg.proc else None, 'action': plan.action,
            'loops': len(reg.loops), 'references': len(reg.refs),
            'rewritten': len(plan.repl) + len(plan.inq_true),
            'aliases': [{'name': a.name, 'selector': a.selector, 'pointer': a.pointer, 'tested': a.tested}
                        for a in plan.aliases],
            'tests': ['%s(%s)' % (t, s) for s, t, m in plan.tests], 'left': left, 'whole': whole}


def write_if_changed(path, data):
    """Write bytes to path unless it already holds them, so that make sees no change."""
    if os.path.lexists(path) and not os.path.islink(path):
        with open(path, 'rb') as f:
            if f.read() == data:
                return False
    elif os.path.islink(path):
        os.unlink(path)
    d = os.path.dirname(path)
    if d and not os.path.isdir(d):
        os.makedirs(d)
    with open(path, 'wb') as f:
        f.write(data)
    return True


def mirror_other_files(src_root, out_root, subdirs, done, link_rest=True):
    """Copy the files under the rewritten directories that are not Fortran sources (headers and
    the like), and link every other top-level entry of the tree, so the copy can be built."""
    for sub in subdirs:
        top = os.path.join(src_root, sub)
        if os.path.isfile(top):
            continue
        for dp, dns, fns in os.walk(top, followlinks=True):
            for fn in fns:
                p = os.path.join(dp, fn)
                if p in done:
                    continue
                q = os.path.join(out_root, os.path.relpath(p, src_root))
                if not os.path.exists(p):           # a dangling link: reproduce it
                    if os.path.lexists(q):
                        os.unlink(q)
                    if not os.path.isdir(os.path.dirname(q)):
                        os.makedirs(os.path.dirname(q))
                    os.symlink(os.readlink(p), q)
                    continue
                with open(p, 'rb') as f:
                    write_if_changed(q, f.read())
    if not link_rest:
        return
    tops = set(s.split(os.sep)[0] for s in subdirs)
    for name in sorted(os.listdir(src_root)):
        q = os.path.join(out_root, name)
        if name in tops or name == '.git' or os.path.lexists(q):
            continue
        os.symlink(os.path.abspath(os.path.join(src_root, name)), q)


def summarise(report):
    tot = {'files': len(report['files']), 'regions': 0, 'loops': 0, 'references': 0, 'rewritten': 0,
           'left': {}, 'actions': {}, 'aliases': 0, 'files_changed': 0, 'whole': 0, 'whole_regions': 0}
    for f, fr in report['files'].items():
        if fr['changed']:
            tot['files_changed'] += 1
        for pr in fr['regions']:
            tot['regions'] += 1
            tot['loops'] += pr['loops']
            tot['references'] += pr['references']
            tot['rewritten'] += pr['rewritten']
            tot['aliases'] += len(pr['aliases'])
            act = pr['action'].split(':')[0] if pr['action'].startswith('left') else pr['action']
            tot['actions'][act] = tot['actions'].get(act, 0) + 1
            for why, items in pr['left'].items():
                tot['left'][why] = tot['left'].get(why, 0) + len(items)
            tot['whole'] += len(pr['whole'])
            tot['whole_regions'] += 1 if pr['whole'] else 0
    return tot


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--src-root', required=True, help='the source tree to read')
    ap.add_argument('--out-root', help='where the rewritten copy is written (omit to only report)')
    ap.add_argument('--subdir', action='append',
                    help='directory under the root to rewrite; repeatable (default: src and config_src, '
                         'or the root itself when it has neither)')
    ap.add_argument('--guard', choices=('test', 'strict', 'leave', 'assume'), default='test',
                    help='a member that may be absent (allocatable, pointer, or reached through a pointer '
                         'or an optional argument) and that the loop uses only under a condition: '
                         'test = two copies of the loop, the rewritten one run only if a run-time test '
                         'finds the member present (default); '
                         'strict = as test, and a use on every iteration is no longer taken as proof '
                         'that the member is present, only a use in the limits of the loop itself; '
                         'leave = leave such references as written; '
                         'assume = as test for pointers, optional arguments and parent structures, but an '
                         'allocatable member itself is associated untested (not standard-conforming '
                         'if it is unallocated; a ROCm 10.2 build must run with MALLOC_PERTURB_=255)')
    ap.add_argument('--pointer-members', choices=('alias', 'leave'), default='alias',
                    help='pointer array components: name them through local pointers declared in the '
                         'procedure (default), or leave them as written')
    ap.add_argument('--present', action='append', default=[], metavar='TYPE%COMPONENT',
                    help='a component that is allocated or associated whenever its structure exists, so '
                         'it needs no run-time test; repeatable, case-insensitive, * and ? match as in '
                         'file names (for example ocean_grid_type%%*)')
    ap.add_argument('--no-infer-present', action='store_true',
                    help='do not work out from the allocate statements of the tree which components '
                         'are always present')
    ap.add_argument('--constructs', choices=('both', 'do-concurrent', 'omp-target'), default='both',
                    help='which outermost constructs to rewrite: do concurrent loops, OpenMP target '
                         'constructs, or both (default both); the others are not read or reported')
    ap.add_argument('--dc-bounds', action='store_true',
                    help='also rewrite the limits in do concurrent headers (they cost nothing as written)')
    ap.add_argument('--check-present', action='store_true',
                    help='before each rewritten loop, stop with a message if a member assumed present is not')
    ap.add_argument('--no-link-rest', action='store_true',
                    help='do not link the other top-level entries of the tree into the copy')
    ap.add_argument('--width', type=int, default=100, help='longest generated line (default 100)')
    ap.add_argument('--max-line', type=int, default=132,
                    help='fail if a changed line is longer than this (default 132)')
    ap.add_argument('--report', help='write the full report to this file as JSON')
    ap.add_argument('--list-left', action='store_true',
                    help='print every reference left as written (other than do concurrent limits and '
                         'pointer components) as file:line: reference: reason')
    ap.add_argument('--strict', action='store_true',
                    help='exit with status 2 if any reference or loop had to be left as written')
    ap.add_argument('--quiet', action='store_true')
    opts = ap.parse_args(argv)

    root = os.path.abspath(opts.src_root)
    subdirs = opts.subdir
    if not subdirs:
        subdirs = [d for d in ('src', 'config_src') if os.path.isdir(os.path.join(root, d))] or ['.']
    files = fortran_files(root, subdirs)
    units = []
    tindex = TypeIndex()
    for p in files:
        u = load_unit(p)
        units.append(u)
        tindex.add_unit(u)
    tindex.link()
    # A scalar component that some offloaded construct assigns may be newer on the device than on
    # the host, so no construct anywhere may read it through an associate name (a host value).
    for u in units:
        u.regions = find_regions(u)
        for reg in u.regions:
            for r in reg.refs:
                classify_ref(r, u, tindex, opts)
                if r.decls and writes_scalar(r, tindex):
                    tindex.device_written.add((owner_type(r), r.path[-1]))

    inferred = set() if opts.no_infer_present else allocation_sites(units, tindex)
    patterns = [x.lower() for x in opts.present]

    def known(tname, cname):
        if (tname, cname) in inferred:
            return True
        key = '%s%%%s' % (tname, cname)
        return any(fnmatch.fnmatchcase(key, pat) for pat in patterns)
    opts.known = known

    report = {'src_root': root, 'out_root': os.path.abspath(opts.out_root) if opts.out_root else None,
              'inferred_present': sorted('%s%%%s' % k for k in inferred),
              'options': {'guard': opts.guard, 'pointer_members': opts.pointer_members,
                          'dc_bounds': opts.dc_bounds, 'check_present': opts.check_present,
                          'present': opts.present, 'infer_present': not opts.no_infer_present},
              'files': {}}
    long_lines = []
    done = set()
    for u in units:
        rel = os.path.relpath(u.src.path, root)
        new, plans = rewrite_unit(u, tindex, opts)
        changed = new != u.src.text
        if changed:
            # an alias is as long as the reference it replaces, so a line that was already too long
            # keeps its length: report only the long lines that the rewrite made
            was = {}
            for line in u.src.text.split('\n'):
                if len(line) > opts.max_line:
                    was[len(line)] = was.get(len(line), 0) + 1
            for n, line in enumerate(new.split('\n')):
                if len(line) > opts.max_line:
                    if was.get(len(line), 0) > 0:
                        was[len(line)] -= 1
                    else:
                        long_lines.append('%s:%d (%d characters)' % (rel, n + 1, len(line)))
        report['files'][rel] = {'changed': changed, 'regions': [plan_report(pl, u) for pl in plans]}
        done.add(u.src.path)
        if opts.out_root:
            write_if_changed(os.path.join(opts.out_root, rel), new.encode('utf-8', 'surrogateescape'))
    if opts.out_root:
        mirror_other_files(root, opts.out_root, subdirs, done, not opts.no_link_rest)
    tot = summarise(report)
    report['summary'] = tot
    report['long_lines'] = long_lines
    report['notes'] = dict((why, NOTES[why]) for why in tot['left'] if why in NOTES)
    if tot['whole']:
        report['notes'][W_WHOLE] = NOTES[W_WHOLE]
    if opts.report:
        with open(opts.report, 'w') as f:
            json.dump(report, f, indent=1, sort_keys=True)
    unhandled = sum(n for why, n in tot['left'].items() if why not in BENIGN)
    if not opts.quiet:
        print('%d files read, %d changed; %d offloaded constructs holding %d loops'
              % (tot['files'], tot['files_changed'], tot['regions'], tot['loops']))
        for act in sorted(tot['actions'], key=lambda a: -tot['actions'][a]):
            print('  %5d  %s' % (tot['actions'][act], act))
        print('%d derived-type references: %d rewritten through %d aliases, %d left as written'
              % (tot['references'], tot['rewritten'], tot['aliases'], tot['references'] - tot['rewritten']))
        for why in sorted(tot['left'], key=lambda w: -tot['left'][w]):
            print('  %5d  %s%s' % (tot['left'][why], why, '' if why in BENIGN else '  *'))
        if unhandled:
            print('  (* counted by --strict: %d)' % unhandled)
        if tot['whole']:
            print('%d constructs also use a structure whole, in %d places (--list-left shows them)'
                  % (tot['whole_regions'], tot['whole']))
    if opts.list_left:
        for rel in sorted(report['files']):
            for pr in report['files'][rel]['regions']:
                for why in sorted(pr['left']):
                    if why in BENIGN:
                        continue
                    for x in pr['left'][why]:
                        print('%s:%d: %s: %s' % (rel, x['line'], x['text'], why))
                for x in pr['whole']:
                    print('%s:%d: %s: %s' % (rel, x['line'], x['text'], W_WHOLE))
        for why in sorted(report['notes']):
            if why not in BENIGN or why == W_WHOLE:
                print('note: %s: %s' % (why, NOTES[why]))
    if not opts.quiet:
        for x in long_lines:
            print('line too long: ' + x)
    if long_lines:
        return 3
    if opts.strict and unhandled:
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
