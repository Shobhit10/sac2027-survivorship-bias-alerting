// promqlfeatures: syntactic features of PromQL expressions, parsed with the Prometheus v3.15.0 parser
// (github.com/prometheus/prometheus v0.315.0). Independent of the Paper S checker (no shared code).
//
//	promqlfeatures -in exprs.jsonl -out features.jsonl
//
// Input: one JSON object per line, {"key": "...", "expr": "..."}.
// Output: one JSON object per line with the parse status and
//   - aggs: every aggregation operator (op, grouping, without) with the NAIVE detector verdicts
//     drops_id (drops all of instance/pod/node) and drops_instance (drops instance);
//   - selectors: every vector selector (metric name + matchers);
//   - absent_args: the selectors inside absent()/absent_over_time() calls;
//   - scalar_cmps: comparisons of a vector against a number literal (op, value);
//   - single_output: the result has at most one series (no grouping labels survive), a heuristic.
//
// NAIVE detector (pre-registered in BASELINE_LINTERS.md §3): an aggregation drops identity iff its op is one of
// sum/avg/min/max/count/group/stddev/stdvar/quantile/count_values and either `by (...)` keeps none of
// {instance, pod, node} (a bare aggregation keeps none) or `without (...)` removes at least one of them.
// topk/bottomk/limitk/limit_ratio keep the input labels and are never flagged.
package main

import (
	"bufio"
	"encoding/json"
	"flag"
	"fmt"
	"math"
	"os"
	"slices"

	"github.com/prometheus/prometheus/promql/parser"
)

type in struct {
	Key  string `json:"key"`
	Expr string `json:"expr"`
}

type agg struct {
	Op            string   `json:"op"`
	Grouping      []string `json:"grouping"`
	Without       bool     `json:"without"`
	DropsID       bool     `json:"drops_id"`
	DropsInstance bool     `json:"drops_instance"`
}

type sel struct {
	Name     string      `json:"name"`
	Matchers [][3]string `json:"matchers"`
}

type absArg struct {
	Fn string `json:"fn"`
	sel
}

type cmp struct {
	Op string `json:"op"`
	// nil (JSON null) when the literal is +Inf/-Inf/NaN, which encoding/json cannot represent
	Value *float64 `json:"value"`
	// "rhs" when the literal is on the right (x > 3), "lhs" when on the left (3 < x)
	Side string `json:"side"`
}

type out struct {
	Key          string   `json:"key"`
	OK           bool     `json:"ok"`
	Err          string   `json:"err,omitempty"`
	Aggs         []agg    `json:"aggs"`
	Selectors    []sel    `json:"selectors"`
	AbsentArgs   []absArg `json:"absent_args"`
	ScalarCmps   []cmp    `json:"scalar_cmps"`
	SingleOutput bool     `json:"single_output"`
	NaiveID      bool     `json:"naive_id"`
	NaiveInst    bool     `json:"naive_instance"`
}

var idLabels = []string{"instance", "pod", "node"}

var poolingOps = map[parser.ItemType]bool{
	parser.SUM: true, parser.AVG: true, parser.MIN: true, parser.MAX: true, parser.COUNT: true,
	parser.GROUP: true, parser.STDDEV: true, parser.STDVAR: true, parser.QUANTILE: true,
	parser.COUNT_VALUES: true,
}

func drops(a *parser.AggregateExpr, ids []string) bool {
	if !poolingOps[a.Op] {
		return false
	}
	hit := false
	for _, g := range a.Grouping {
		if slices.Contains(ids, g) {
			hit = true
			break
		}
	}
	if a.Without {
		return hit
	}
	return !hit
}

func selOf(vs *parser.VectorSelector) sel {
	s := sel{Name: vs.Name, Matchers: [][3]string{}}
	for _, m := range vs.LabelMatchers {
		if m.Name == "__name__" {
			if s.Name == "" && m.Type.String() == "=" {
				s.Name = m.Value
			}
			continue
		}
		s.Matchers = append(s.Matchers, [3]string{m.Name, m.Type.String(), m.Value})
	}
	return s
}

func firstVectorSelector(n parser.Node) *parser.VectorSelector {
	var found *parser.VectorSelector
	parser.Inspect(n, func(c parser.Node, _ []parser.Node) error {
		if found != nil {
			return fmt.Errorf("stop")
		}
		if vs, ok := c.(*parser.VectorSelector); ok {
			found = vs
			return fmt.Errorf("stop")
		}
		return nil
	})
	return found
}

func finite(v float64) *float64 {
	if math.IsInf(v, 0) || math.IsNaN(v) {
		return nil
	}
	return &v
}

func isScalar(e parser.Expr) bool {
	return e.Type() == parser.ValueTypeScalar
}

// single reports whether the expression yields at most one series (no grouping labels survive).
func single(e parser.Expr) bool {
	switch n := e.(type) {
	case *parser.NumberLiteral, *parser.StringLiteral:
		return true
	case *parser.ParenExpr:
		return single(n.Expr)
	case *parser.UnaryExpr:
		return single(n.Expr)
	case *parser.StepInvariantExpr:
		return single(n.Expr)
	case *parser.SubqueryExpr:
		return single(n.Expr)
	case *parser.MatrixSelector, *parser.VectorSelector:
		return false
	case *parser.AggregateExpr:
		switch n.Op {
		case parser.TOPK, parser.BOTTOMK, parser.LIMITK, parser.LIMIT_RATIO:
			return single(n.Expr)
		case parser.COUNT_VALUES:
			return false
		}
		if n.Without {
			return false
		}
		return len(n.Grouping) == 0
	case *parser.Call:
		switch n.Func.Name {
		case "absent", "absent_over_time", "vector", "scalar", "time", "pi":
			return true
		case "label_replace", "label_join":
			return false
		}
		for _, a := range n.Args {
			if a.Type() == parser.ValueTypeVector || a.Type() == parser.ValueTypeMatrix {
				return single(a)
			}
		}
		return true
	case *parser.BinaryExpr:
		if isScalar(n.LHS) && isScalar(n.RHS) {
			return true
		}
		if isScalar(n.LHS) {
			return single(n.RHS)
		}
		if isScalar(n.RHS) {
			return single(n.LHS)
		}
		if n.Op == parser.LOR {
			return single(n.LHS) && single(n.RHS)
		}
		if n.VectorMatching != nil && n.VectorMatching.On && len(n.VectorMatching.MatchingLabels) == 0 &&
			n.VectorMatching.Card == parser.CardOneToOne && n.Op != parser.LAND && n.Op != parser.LUNLESS {
			return true
		}
		return single(n.LHS)
	}
	return false
}

func analyse(key, expr string, p parser.Parser) out {
	o := out{Key: key, Aggs: []agg{}, Selectors: []sel{}, AbsentArgs: []absArg{}, ScalarCmps: []cmp{}}
	e, err := p.ParseExpr(expr)
	if err != nil {
		o.Err = err.Error()
		return o
	}
	o.OK = true
	parser.Inspect(e, func(n parser.Node, _ []parser.Node) error {
		switch x := n.(type) {
		case *parser.AggregateExpr:
			a := agg{Op: x.Op.String(), Grouping: x.Grouping, Without: x.Without,
				DropsID: drops(x, idLabels), DropsInstance: drops(x, []string{"instance"})}
			if a.Grouping == nil {
				a.Grouping = []string{}
			}
			o.Aggs = append(o.Aggs, a)
			o.NaiveID = o.NaiveID || a.DropsID
			o.NaiveInst = o.NaiveInst || a.DropsInstance
		case *parser.VectorSelector:
			o.Selectors = append(o.Selectors, selOf(x))
		case *parser.Call:
			if x.Func.Name == "absent" || x.Func.Name == "absent_over_time" {
				if vs := firstVectorSelector(x); vs != nil {
					o.AbsentArgs = append(o.AbsentArgs, absArg{Fn: x.Func.Name, sel: selOf(vs)})
				}
			}
		case *parser.BinaryExpr:
			if x.Op.IsComparisonOperator() {
				if nl, ok := x.RHS.(*parser.NumberLiteral); ok && !isScalar(x.LHS) {
					o.ScalarCmps = append(o.ScalarCmps, cmp{Op: x.Op.String(), Value: finite(nl.Val), Side: "rhs"})
				} else if nl, ok := x.LHS.(*parser.NumberLiteral); ok && !isScalar(x.RHS) {
					o.ScalarCmps = append(o.ScalarCmps, cmp{Op: x.Op.String(), Value: finite(nl.Val), Side: "lhs"})
				}
			}
		}
		return nil
	})
	o.SingleOutput = single(e)
	return o
}

func main() {
	inPath := flag.String("in", "", "input JSONL")
	outPath := flag.String("out", "", "output JSONL")
	flag.Parse()
	fi, err := os.Open(*inPath)
	if err != nil {
		panic(err)
	}
	defer fi.Close()
	fo, err := os.Create(*outPath)
	if err != nil {
		panic(err)
	}
	defer fo.Close()
	w := bufio.NewWriter(fo)
	defer w.Flush()
	p := parser.NewParser(parser.Options{EnableExperimentalFunctions: true})
	sc := bufio.NewScanner(fi)
	sc.Buffer(make([]byte, 1<<20), 1<<26)
	enc := json.NewEncoder(w)
	enc.SetEscapeHTML(false)
	for sc.Scan() {
		var x in
		if err := json.Unmarshal(sc.Bytes(), &x); err != nil {
			panic(err)
		}
		if err := enc.Encode(analyse(x.Key, x.Expr, p)); err != nil {
			panic(err)
		}
	}
	if err := sc.Err(); err != nil {
		panic(err)
	}
}
