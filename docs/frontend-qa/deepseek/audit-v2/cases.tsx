import Card from "@/components/genui/GenuiBlockCard";
import {parseAnswerParts} from "@/components/genui/parse";
const prefix=":::otaku-ui-v1 ";
const data=prefix+JSON.stringify({specVersion:1,root:{type:"Stack",children:[
  {type:"ChoiceGroup",id:"genre",label:"类型",multiple:true,options:[{label:"悬疑",value:"a"},{label:"科幻",value:"b"}]},
  {type:"DatePicker",id:"day",label:"日期"},
  {type:"Button",label:"加入输入框",action:"addSelectionToComposer",sources:["genre","day"]}
]}});
const parsed=parseAnswerParts(data,true)[0];
if(parsed.kind!=="block")throw Error("fixture invalid");
const card=(id:string,rev:string|null)=><Card key={id} messageId={id} revisionId={rev} blockIndex={0} block={parsed.block} interactive />;
const pick=()=>fireEvent.click(screen.getByRole('button',{name:'悬疑'}));
const stage=()=>fireEvent.click(screen.getByTestId('genui-add-to-draft'));
it("clearing one of two controls must remove its earlier contribution when staged again",()=>{
 const onSend=vi.fn();
 render(<>{card("runA:assistant","v1")}<ChatInput {...createProps({onSend})}/></>);
 pick();fireEvent.change(screen.getByTestId('genui-date-input'),{target:{value:'2027-01-12'}});stage();
 expect(chips()).toHaveLength(2);
 pick();stage();
 fireEvent.change(screen.getByRole('textbox',{name:'消息内容'}),{target:{value:'保留日期'}});
 fireEvent.click(screen.getByRole('button',{name:'Send'}));
 expect(onSend.mock.calls[0][1].map((r:any)=>r.target.control_id)).toEqual(['day']);
});
it("selection persists when the same streamed block receives its committed entry id",()=>{
 const view=render(card('assistant-runB',null));pick();
 const selected=()=>screen.getByRole('button',{name:'悬疑'}).getAttribute('aria-pressed');
 expect(selected()).toBe('true');view.rerender(card('runB:assistant','v1'));expect(selected()).toBe('true');
});
it("single over-limit line never leaks source JSON into prose",()=>{
 const parts=parseAnswerParts(prefix+JSON.stringify({specVersion:1,root:{type:"Text",text:"x".repeat(18000)}}),true);
 expect(parts.some(p=>p.kind==='text'&&p.text.includes(prefix))).toBe(false)
});
it("split reserved prefix is held until disambiguated",()=>{
 const parts=parseAnswerParts('正文\n:::otaku-ui-v',true,true);
 expect(parts.some(p=>p.kind==='text'&&p.text.includes(':::otaku-ui-v'))).toBe(false)
});
