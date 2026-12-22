"""Bounded exact decimal arithmetic and comparable offers; no eval or code execution."""
import ast
import operator
import re
from decimal import Decimal,InvalidOperation,localcontext,ROUND_CEILING,ROUND_FLOOR,ROUND_HALF_UP


def number(value):
    if isinstance(value,bool) or not isinstance(value,(str,int,float,Decimal)):
        raise ValueError('请输入明确的数字')
    text=str(value).strip()
    if len(text)>80:raise ValueError('数字过长')
    try:result=Decimal(text)
    except InvalidOperation:raise ValueError('不是有效数字') from None
    if not result.is_finite() or abs(result)>Decimal('1e24') or (result and result.adjusted() < -24):
        raise ValueError('数字超出支持范围')
    return result


def fmt(value,places=12):
    value=number(value)
    with localcontext() as ctx:
        ctx.prec=60
        value=value.quantize(Decimal(1).scaleb(-places),rounding=ROUND_HALF_UP)
    return format(value,'f').rstrip('0').rstrip('.') if '.' in format(value,'f') else format(value,'f')


def calculate(expression):
    expression=str(expression).strip().replace('×','*').replace('÷','/').replace('−','-').replace('，',',')
    if not expression or len(expression)>1500:raise ValueError('计算式为空或过长')
    try:tree=ast.parse(expression,mode='eval')
    except SyntaxError:raise ValueError('计算式格式无效') from None
    if len(list(ast.walk(tree)))>180:raise ValueError('计算式过于复杂，请分步计算')
    ops={ast.Add:operator.add,ast.Sub:operator.sub,ast.Mult:operator.mul,ast.Div:operator.truediv,ast.FloorDiv:operator.floordiv,ast.Mod:operator.mod}
    def visit(node):
        if isinstance(node,ast.Expression):return visit(node.body)
        if isinstance(node,ast.Constant) and type(node.value) in (int,float):return number(ast.get_source_segment(expression,node))
        if isinstance(node,ast.UnaryOp) and isinstance(node.op,(ast.UAdd,ast.USub)):
            v=visit(node.operand);return v if isinstance(node.op,ast.UAdd) else -v
        if isinstance(node,ast.BinOp):
            a,b=visit(node.left),visit(node.right)
            if isinstance(node.op,ast.Pow):
                if b!=b.to_integral_value() or abs(b)>12:raise ValueError('幂指数只支持-12到12的整数')
                return number(a**int(b))
            if type(node.op) not in ops:raise ValueError('不支持该运算')
            if isinstance(node.op,(ast.Div,ast.FloorDiv,ast.Mod)) and b==0:raise ValueError('除数不能为零')
            return number(ops[type(node.op)](a,b))
        if isinstance(node,ast.Call) and isinstance(node.func,ast.Name) and not node.keywords:
            name=node.func.id
            if name not in ('sum','mean','min','max','abs','sqrt','ceil','floor','round'):raise ValueError('不支持该函数')
            nodes=node.args
            if len(nodes)==1 and isinstance(nodes[0],(ast.List,ast.Tuple)):nodes=nodes[0].elts
            if not 1<=len(nodes)<=60:raise ValueError('计算参数数量不合适')
            args=[visit(x) for x in nodes]
            if name=='sum':return number(sum(args,Decimal(0)))
            if name=='mean':return number(sum(args,Decimal(0))/len(args))
            if name=='min':return min(args)
            if name=='max':return max(args)
            if name=='round':
                if len(args)>2:raise ValueError('round最多两个参数')
                n=args[1] if len(args)==2 else Decimal(0)
                if n!=n.to_integral_value() or not -6<=n<=12:raise ValueError('小数位数不支持')
                return number(args[0].quantize(Decimal(1).scaleb(-int(n)),rounding=ROUND_HALF_UP))
            if len(args)!=1:raise ValueError('该函数只接受一个参数')
            a=args[0]
            if name=='abs':return abs(a)
            if name=='sqrt':
                if a<0:raise ValueError('不能对负数开平方')
                return number(a.sqrt())
            return a.to_integral_value(rounding=ROUND_CEILING if name=='ceil' else ROUND_FLOOR)
        raise ValueError('只允许数字、四则运算和受支持的计算函数')
    try:
        with localcontext() as ctx:ctx.prec=40;value=visit(tree)
    except (InvalidOperation,OverflowError,ZeroDivisionError):raise ValueError('计算超出支持范围') from None
    return {'expression':expression,'value':fmt(value),'precision':'十进制计算，结果最多保留12位小数'}


UNITS={'斤':('weight',Decimal('.5'),'公斤'),'公斤':('weight',Decimal(1),'公斤'),'千克':('weight',Decimal(1),'公斤'),'kg':('weight',Decimal(1),'公斤'),
       '克':('weight',Decimal('.001'),'公斤'),'g':('weight',Decimal('.001'),'公斤'),'升':('volume',Decimal(1),'升'),'l':('volume',Decimal(1),'升'),
       '毫升':('volume',Decimal('.001'),'升'),'ml':('volume',Decimal('.001'),'升'),'个':('count',Decimal(1),'个'),'件':('count',Decimal(1),'个')}


def compare_offers(offers,need_quantity=None,need_unit=None):
    if not isinstance(offers,list) or not 2<=len(offers)<=20:raise ValueError('请提供2到20个商品的价格、数量和单位')
    out=[];family=None;base=None
    with localcontext() as ctx:
        ctx.prec=40
        for i,item in enumerate(offers):
            if not isinstance(item,dict):raise ValueError('商品格式无效')
            unit=str(item.get('unit','')).lower().strip()
            if unit not in UNITS:raise ValueError('单位不明，请说明斤、公斤、克、升、毫升或个')
            fam,scale,label=UNITS[unit]
            if family and family!=fam:raise ValueError('重量、容量和件数不能直接比较，请统一规格')
            family,base=fam,label
            price,quantity=number(item.get('price')),number(item.get('quantity'))
            if price<=0 or quantity<=0:raise ValueError('商品价格和数量必须大于零')
            if str(item.get('currency','CNY')).upper() not in ('CNY','RMB','人民币'):raise ValueError('当前仅比较人民币报价；不同币种不能直接混算')
            amount=quantity*scale
            row={'name':str(item.get('name') or chr(65+i))[:60],'price':fmt(price),'quantity':fmt(quantity),'unit':unit,
                 'per_yuan_quantity':fmt(quantity/price),'yuan_per_original_unit':fmt(price/quantity),'base_quantity':fmt(amount),'base_unit':base,'yuan_per_base_unit':fmt(price/amount)}
            if need_quantity is not None:
                if need_unit not in UNITS or UNITS[need_unit][0]!=family:raise ValueError('需求量的单位与商品不一致')
                need=number(need_quantity)*UNITS[need_unit][1]
                if need<=0:raise ValueError('需求量应大于零')
                packages=(need/amount).to_integral_value(rounding=ROUND_CEILING)
                if packages>1000000:raise ValueError('所需包装数量过大')
                row.update(packages=int(packages),total_price=fmt(packages*price),total_quantity=fmt(packages*amount),surplus_quantity=fmt(packages*amount-need))
            out.append(row)
    result={'offers':out,'base_unit':base,'best_unit_price':min(out,key=lambda r:number(r['yuan_per_base_unit']))['name'],
            'assumptions':'仅按提供的价格和数量比较；斤按500克；不推测品质、运费、折扣或库存。'}
    if need_quantity is not None:result['lowest_total_price']=min(out,key=lambda r:number(r['total_price']))['name']
    return result


def render_compare(result):
    lines=[]
    for x in result['offers']:
        line=f"{x['name']}：{x['price']}元/{x['quantity']}{x['unit']}；每元{x['per_yuan_quantity']}{x['unit']}；每{x['unit']}{x['yuan_per_original_unit']}元；每{x['base_unit']}{x['yuan_per_base_unit']}元。"
        if 'packages'in x:line+=f" 满足需求需{x['packages']}包，合计{x['total_price']}元，余量{x['surplus_quantity']}{x['base_unit']}。"
        lines.append(line)
    lines.append('按统一单位单价最低：'+result['best_unit_price']+'。')
    if 'lowest_total_price'in result:lines.append('按同款整包购买的总花费最低：'+result['lowest_total_price']+'。')
    if 'lowest_total_price'in result:lines.append('最低单价与最低总花费'+('是同一个选择。' if result['lowest_total_price']==result['best_unit_price'] else '不是同一个选择。'))
    return '\n'.join(lines)


def quick_compare(text):
    if not re.search(r'每(?:块钱|元|斤|公斤)|比价|划算|单价|便宜|整包|几包',text):return None
    if re.search(r'折扣|满减|运费|预算|打折',text):return None
    n=r'\d+(?:\.\d+)?';u=r'公斤|千克|毫升|斤|克|kg|ml|g|升|个'
    pattern=rf'({n})\s*(?:块钱|块|元)\s*({n})\s*({u})|({n})\s*({u})\s*({n})\s*(?:块钱|块|元)'
    offers=[]
    for m in re.finditer(pattern,text,re.I):
        p,q,unit=(m[1],m[2],m[3]) if m[1] else (m[6],m[4],m[5])
        offers.append({'price':p,'quantity':q,'unit':unit.lower()})
    if len(offers)<2:return None
    need=re.search(rf'至少(?:要|买|购买)?\s*({n})\s*({u})',text,re.I)
    if re.search(r'整包|至少',text) and not need:return None
    return compare_offers(offers,need[1] if need else None,need[2].lower() if need else None)
