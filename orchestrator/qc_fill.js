// Fill capture - the user's "Fill Capture" userscript (2026-12-11), unchanged, run by orchestrator/qc_bar.py in the
// System 1 tab (the assistant's Fill capture button, and Prepare all instructions in the Capture section) with the
// case's values from its System 2 snapshot only.  Returns the problems (empty = all three fields filled).
async ([customerId, accountNumber, fundName]) => {
  const norm=value=>String(value||'').replace(/\s+/g,' ').trim().toLowerCase(),sleep=ms=>new Promise(r=>setTimeout(r,ms));
  function findContainer(label){return [...document.querySelectorAll('.awInfobox')].find(box=>{const text=box.querySelector('.awInfobox_header .awLabel');return text&&norm(text.textContent)===norm(label)})}
  function setValue(input,value){const setter=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set;input.focus();setter.call(input,value);input.dispatchEvent(new Event('input',{bubbles:true}));input.dispatchEvent(new Event('change',{bubbles:true}));input.blur()}
  async function fillText(label,value){const container=findContainer(label);if(!container)throw new Error(`${label} field not found.`);const input=container.querySelector('input.awTextInput_input[type="text"]');if(!input)throw new Error(`${label} input not found.`);if(input.disabled||input.readOnly)throw new Error(`${label} is not editable.`);setValue(input,value);await sleep(60);if(input.value!==value)throw new Error(`${label} value was not retained.`);return true}
  async function fillFund(fund){const container=findContainer('Fund Name');if(!container)throw new Error('Fund Name field not found.');const dropdown=container.querySelector('.awDropdownList');if(!dropdown)throw new Error('Fund dropdown not found.');const selected=dropdown.querySelector('input.awTextInput_input[readonly]');if(selected&&norm(selected.value)===norm(fund))return true;const arrow=dropdown.querySelector('.awDropdownList_arrowIcon');(arrow||dropdown).click();let search=null;for(let i=0;i<20;i++){search=dropdown.querySelector('.awDropdownList_popup .awSearchField input.awTextInput_input');if(search)break;await sleep(25)}if(!search)throw new Error('Fund search input not found.');setValue(search,fund);let option=null;for(let i=0;i<40;i++){option=[...dropdown.querySelectorAll('.awDropdownList_popup [role="option"]')].find(el=>norm(el.textContent)===norm(fund));if(option)break;await sleep(50)}if(!option)throw new Error(`Exact fund not found: ${fund}`);option.click();for(let i=0;i<20;i++){if(selected&&norm(selected.value)===norm(fund))return true;await sleep(50)}throw new Error('Fund selection could not be verified.')}
  const errors=[];
  try{await fillText('Client Number',customerId)}catch(error){errors.push('Client Number: '+error.message)}
  try{await fillText('Client Account Number',accountNumber)}catch(error){errors.push('Client Account Number: '+error.message)}
  try{await fillFund(fundName)}catch(error){errors.push('Fund Name: '+error.message)}
  if(!errors.length)console.log('[Fill capture] All three fields populated.');
  return errors
}
